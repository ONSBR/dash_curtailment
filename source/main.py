from pathlib import Path
import sys
import re
import unicodedata
import pandas as pd
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import gc
import shutil


# ---------------------------------------------------------------------------
# Constantes do módulo
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SCRIPT_DIR.parent / "output"
HISTORY_DIR = SCRIPT_DIR.parent / "output_history"
MAX_HISTORICO = 5  # mantém os últimos N backups de execução

DTYPES_GEN = {
    "CASO": "category", "SUBSISTEMA": "category", "FONTE": "category",
    "CODSUBS": "int16", "ANO": "int16", "MES": "int8", "HORA": "int8",
}
DTYPES_CARGA = {
    "CASO": "category", "SUBSISTEMA": "category",
    "PERFIL": "category", "PATAMAR": "int8",
    "CODSUBS": "int16", "ANO": "int16", "MES": "int8", "HORA": "int8",
}


# Limites de exportação reconhecidos em limites.csv.  Os quatro campos de
# fluxo identificam inequivocamente o agrupamento, independentemente do nome
# ou do código recebido do deck.
LIMIT_KEY_COLUMNS = ["CASO", "ANO", "MES", "HORA", "PATAMAR"]
LIMIT_FLOW_COLUMNS = [
    "SUBSISTEMA_DE1", "SUBSISTEMA_PARA1",
    "SUBSISTEMA_DE2", "SUBSISTEMA_PARA2",
]
LIMIT_NNE_FLOW = (3, 1, 4, 1)
LIMIT_NE_FLOW = (3, 4, 3, 1)
REQUIRED_LIMIT_COLUMNS = LIMIT_KEY_COLUMNS + ["VALOR"] + LIMIT_FLOW_COLUMNS


def downcast_float64_cols(df: pd.DataFrame) -> pd.DataFrame:
    """Converte colunas float64 para float32 para otimização de memória e desempenho."""
    for c in df.select_dtypes(include=["float64"]).columns:
        df[c] = df[c].astype(np.float32)
    return df


# Alias para retrocompatibilidade
_downcast_float64_cols = downcast_float64_cols


def get_data():
    """
    Lê os 5 CSVs obrigatórios em ../input (relativo a este arquivo) e retorna:
    carga, gerns, gersim, limites, mmgd (nessa ordem).
    Se faltar algum, levanta FileNotFoundError informando quais faltaram.
    """
    input_dir = SCRIPT_DIR.parent / "input"

    nomes = {
        "carga": "carga.csv",
        "gerns": "gerns.csv",
        "gersim": "gersim.csv",
        "limites": "limites.csv",
        "mmgd": "mmgd.csv",
    }

    faltando = [arq for arq in nomes.values() if not (input_dir / arq).exists()]
    if faltando:
        raise FileNotFoundError(
            "Arquivos de entrada ausentes.\n"
            f"Pasta verificada: {input_dir}\n"
            "Faltando: " + ", ".join(faltando)
        )

    # Usa constantes de módulo (dtypes categóricos otimizados)
    _cat_dtypes_gen = DTYPES_GEN
    _cat_dtypes_carga = DTYPES_CARGA

    carga   = pd.read_csv(input_dir / nomes["carga"],   dtype=_cat_dtypes_carga)
    gerns   = pd.read_csv(input_dir / nomes["gerns"],   dtype=_cat_dtypes_gen)
    gersim  = pd.read_csv(input_dir / nomes["gersim"],  dtype=_cat_dtypes_gen)
    limites = pd.read_csv(input_dir / nomes["limites"])
    mmgd    = pd.read_csv(input_dir / nomes["mmgd"],    dtype=_cat_dtypes_gen)

    # Converte floats para float32 (sem arredondar)
    carga  = downcast_float64_cols(carga)
    gerns  = downcast_float64_cols(gerns)
    gersim = downcast_float64_cols(gersim)
    mmgd   = downcast_float64_cols(mmgd)

    return carga, gerns, gersim, limites, mmgd


def transforma_limites(limites: pd.DataFrame) -> pd.DataFrame:
    """Transforma os dois limites de exportação em colunas por instante.

    ``limites.csv`` deve conter, para cada chave temporal, exatamente uma
    linha NNE (fluxos 3→1 e 4→1) e uma NE (fluxos 3→4 e 3→1).  A validação é
    feita aqui também para proteger a execução por linha de comando, que não
    passa pela interface Streamlit.
    """
    missing = [c for c in REQUIRED_LIMIT_COLUMNS if c not in limites.columns]
    if missing:
        raise KeyError(
            "limites.csv não contém as colunas obrigatórias para os dois "
            f"limites: {', '.join(missing)}"
        )

    work = limites[REQUIRED_LIMIT_COLUMNS].copy()
    for col in LIMIT_FLOW_COLUMNS:
        work[col] = pd.to_numeric(work[col], errors="coerce")
    work["VALOR"] = pd.to_numeric(work["VALOR"], errors="coerce")

    flow = list(LIMIT_FLOW_COLUMNS)
    mask_nne = work[flow].eq(LIMIT_NNE_FLOW).all(axis=1)
    mask_ne = work[flow].eq(LIMIT_NE_FLOW).all(axis=1)
    selected = work.loc[mask_nne | mask_ne].copy()
    selected["TIPO_LIMITE"] = np.where(mask_nne.loc[selected.index], "NNE", "NE")

    if selected.empty or not mask_nne.any() or not mask_ne.any():
        raise ValueError(
            "limites.csv deve conter os dois limites: NNE (fluxos 3→1, 4→1) "
            "e NE (fluxos 3→4, 3→1)."
        )
    if selected["VALOR"].isna().any():
        raise ValueError("limites.csv possui VALOR inválido para um limite NNE ou NE.")

    duplicates = selected.duplicated(LIMIT_KEY_COLUMNS + ["TIPO_LIMITE"], keep=False)
    if duplicates.any():
        exemplo = selected.loc[duplicates, LIMIT_KEY_COLUMNS + ["TIPO_LIMITE"]].head(3)
        raise ValueError(
            "limites.csv possui mais de um valor para o mesmo limite e instante. "
            f"Exemplos: {exemplo.to_dict(orient='records')}"
        )

    pivot = selected.pivot(
        index=LIMIT_KEY_COLUMNS, columns="TIPO_LIMITE", values="VALOR"
    ).reset_index()
    pivot.columns.name = None
    pivot = pivot.rename(columns={"NNE": "LIMITE_NNE", "NE": "LIMITE_NE"})

    missing_types = [c for c in ["LIMITE_NNE", "LIMITE_NE"] if c not in pivot.columns]
    incomplete = (
        pd.Series(True, index=pivot.index)
        if missing_types
        else pivot[["LIMITE_NNE", "LIMITE_NE"]].isna().any(axis=1)
    )
    if missing_types or incomplete.any():
        raise ValueError(
            "limites.csv deve ter um limite NNE e um limite NE para cada chave "
            "(CASO, ANO, MES, HORA, PATAMAR)."
        )

    return pivot[LIMIT_KEY_COLUMNS + ["LIMITE_NNE", "LIMITE_NE"]]


def validate_input_dataframes(
    carga: pd.DataFrame,
    gerns: pd.DataFrame,
    gersim: pd.DataFrame,
    limites: pd.DataFrame,
    mmgd: pd.DataFrame,
) -> list[str]:
    """
    Executa todas as validações estruturais, temporais e de regras físicas sobre
    os 5 dataframes de entrada. Retorna uma lista de strings com os erros encontrados
    (lista vazia se todos os dados estiverem válidos).
    """
    errors: list[str] = []
    dataframes = {
        "carga.csv": carga,
        "gerns.csv": gerns,
        "gersim.csv": gersim,
        "limites.csv": limites,
        "mmgd.csv": mmgd,
    }

    # 1) Validar datas inválidas
    for fname, df in dataframes.items():
        if "DATA" in df.columns:
            dt = pd.to_datetime(df["DATA"], errors="coerce", utc=False)
            nat_count = dt.isna().sum()
            if nat_count > 0:
                errors.append(
                    f"**{fname}**: {nat_count} linhas com datas inválidas na coluna DATA."
                )

    # 2) Validar intervalo mensal (referência: carga.csv)
    c_data = pd.to_datetime(carga["DATA"], errors="coerce", utc=False)
    if c_data.notna().all() and not c_data.empty:
        min_month = c_data.dt.to_period("M").min()
        max_month = c_data.dt.to_period("M").max()

        for fname in ["gerns.csv", "gersim.csv", "limites.csv", "mmgd.csv"]:
            df = dataframes[fname]
            if "DATA" in df.columns:
                d = pd.to_datetime(df["DATA"], errors="coerce", utc=False)
                pm = d.dropna().dt.to_period("M")
                below = (pm < min_month).sum()
                above = (pm > max_month).sum()
                if below or above:
                    errors.append(
                        f"**{fname}**: {below} linhas com mês anterior a {min_month}; "
                        f"{above} linhas com mês posterior a {max_month}."
                    )

    # 3) Validar CODSUBS (subconjunto de carga.csv)
    if "CODSUBS" in carga.columns:
        base_codsubs = set(carga["CODSUBS"].dropna().astype(str).unique())
        for fname in ["gerns.csv", "gersim.csv", "mmgd.csv"]:
            df = dataframes[fname]
            if "CODSUBS" in df.columns:
                vals = set(df["CODSUBS"].dropna().astype(str).unique())
                diff = vals - base_codsubs
                if diff:
                    sample = ", ".join(list(sorted(diff))[:10])
                    extra = f" (+{len(diff)-10} outros)" if len(diff) > 10 else ""
                    errors.append(
                        f"**{fname}**: CODSUBS não presentes em carga.csv: {sample}{extra}"
                    )

    # 4) Validar limites de exportação via transforma_limites
    try:
        transforma_limites(limites)
    except (KeyError, ValueError) as exc:
        errors.append(f"**limites.csv**: {exc}")

    # 5) Validar que NÃO existem valores negativos
    if "VALOR" in carga.columns:
        neg_carga = (pd.to_numeric(carga["VALOR"], errors="coerce") < 0).sum()
        if neg_carga > 0:
            errors.append(
                f"**carga.csv**: {neg_carga} linhas com valor negativo na coluna VALOR."
            )

    if "VALOR" in limites.columns:
        neg_lim = (pd.to_numeric(limites["VALOR"], errors="coerce") < 0).sum()
        if neg_lim > 0:
            errors.append(
                f"**limites.csv**: {neg_lim} linhas com valor negativo na coluna VALOR."
            )

    for fname in ["gerns.csv", "gersim.csv", "mmgd.csv"]:
        df = dataframes[fname]
        if "Geracao_Min" in df.columns:
            neg_min = (pd.to_numeric(df["Geracao_Min"], errors="coerce") < 0).sum()
            if neg_min > 0:
                errors.append(
                    f"**{fname}**: {neg_min} linhas com valor negativo na coluna Geracao_Min."
                )
        if "Geracao_Max" in df.columns:
            neg_max = (pd.to_numeric(df["Geracao_Max"], errors="coerce") < 0).sum()
            if neg_max > 0:
                errors.append(
                    f"**{fname}**: {neg_max} linhas com valor negativo na coluna Geracao_Max."
                )

    # 6) Validar Coerência de Piso e Teto (Geracao_Min <= Geracao_Max)
    for fname in ["gerns.csv", "gersim.csv", "mmgd.csv"]:
        df = dataframes[fname]
        if "Geracao_Min" in df.columns and "Geracao_Max" in df.columns:
            g_min = pd.to_numeric(df["Geracao_Min"], errors="coerce")
            g_max = pd.to_numeric(df["Geracao_Max"], errors="coerce")
            piso_maior_teto = (g_min > g_max + 0.001).sum()
            if piso_maior_teto > 0:
                errors.append(
                    f"**{fname}**: {piso_maior_teto} linhas com incoerência de piso e teto (Geracao_Min > Geracao_Max)."
                )

    # 7) Validar Mínimo = Máximo para fontes inflexíveis (MMGD, PCT, PCH, etc.)
    # Somente UHE, UTE, EOL e UFV podem ter valores mínimos diferentes dos máximos.
    fontes_flexiveis = {"UHE", "UTE", "EOL", "UFV"}
    for fname in ["gerns.csv", "gersim.csv", "mmgd.csv"]:
        df = dataframes[fname]
        if "FONTE" in df.columns and "Geracao_Min" in df.columns and "Geracao_Max" in df.columns:
            mask_inflexiveis = ~df["FONTE"].isin(fontes_flexiveis)
            if mask_inflexiveis.any():
                g_min_f = pd.to_numeric(df.loc[mask_inflexiveis, "Geracao_Min"], errors="coerce")
                g_max_f = pd.to_numeric(df.loc[mask_inflexiveis, "Geracao_Max"], errors="coerce")
                diff_fixas = (g_min_f - g_max_f).abs() > 0.001
                count_diff = diff_fixas.sum()
                if count_diff > 0:
                    infratoras = sorted(df.loc[mask_inflexiveis].loc[diff_fixas, "FONTE"].dropna().astype(str).unique())
                    errors.append(
                        f"**{fname}**: {count_diff} linhas das fontes {', '.join(infratoras)} possuem "
                        f"Mínimo diferente de Máximo. Somente as fontes UHE, UTE, EOL e UFV podem ter "
                        "valores mínimos diferentes dos máximos (MMGD, PCT e PCH devem ter Mínimo = Máximo)."
                    )

    # 8) Validar OCORRENCIA_CENARIO em gerns, gersim, mmgd (numérico, não-negativo e soma ~ 1.0)
    for fname in ["gerns.csv", "gersim.csv", "mmgd.csv"]:
        df = dataframes[fname]
        if "OCORRENCIA_CENARIO" in df.columns:
            oc = pd.to_numeric(df["OCORRENCIA_CENARIO"], errors="coerce")
            nan_count = oc.isna().sum()
            if nan_count > 0:
                errors.append(f"**{fname}**: {nan_count} linhas com valor inválido/vazio na coluna OCORRENCIA_CENARIO.")
            neg_count = (oc < 0).sum()
            if neg_count > 0:
                errors.append(f"**{fname}**: {neg_count} linhas com probabilidade negativa na coluna OCORRENCIA_CENARIO.")

            # Checar se a soma dos cenários distintos por mês fecha em ~1.0
            check_cols = [c for c in ["CASO", "ANO", "MES", "CENARIO"] if c in df.columns]
            if len(check_cols) >= 3 and "CENARIO" in check_cols:
                grp_cols = [c for c in ["CASO", "ANO", "MES"] if c in df.columns]
                u_scen = df[check_cols + ["OCORRENCIA_CENARIO"]].drop_duplicates(subset=check_cols)
                u_scen["_oc"] = pd.to_numeric(u_scen["OCORRENCIA_CENARIO"], errors="coerce").fillna(0.0)
                sums = u_scen.groupby(grp_cols, observed=True)["_oc"].sum()
                bad_sums = sums[(sums - 1.0).abs() > 0.005]
                if not bad_sums.empty:
                    detalhes = [f"{k}: soma = {v:.4f}" for k, v in bad_sums.head(3).items()]
                    errors.append(
                        f"**{fname}**: A soma das probabilidades de OCORRENCIA_CENARIO para cada período deve ser 1.0 (100%). "
                        f"Períodos divergentes: {', '.join(detalhes)}" + (f" (+{len(bad_sums)-3} outros)" if len(bad_sums) > 3 else "")
                    )

    return errors


def _expandir_casos(df: pd.DataFrame, todos_casos: pd.Series) -> pd.DataFrame:
    """
    Garante que o df contenha todas as chaves 'CASO' em 'todos_casos'.
    Para cada CASO faltante, duplica o df e seta CASO=<faltante>.
    """
    df = df.copy()
    casos_df = df["CASO"].drop_duplicates().astype(str)
    todos = pd.Index(todos_casos.astype(str))
    faltantes = todos.difference(casos_df)

    if len(faltantes) == 0:
        return df

    duplicados = []
    for caso in faltantes:
        dup = df.copy()
        dup["CASO"] = caso  # força o CASO novo nas linhas duplicadas
        duplicados.append(dup)

    if duplicados:
        df = pd.concat([df] + duplicados, ignore_index=True)

    return df

def _expandir_cenario_por_mes(
    df: pd.DataFrame,
    posicao: str,
    u_gerns: pd.DataFrame,
    u_gersim: pd.DataFrame,
    u_mmgd: pd.DataFrame
) -> pd.DataFrame:
    """
    Duplica linhas para formar as combinações de CENARIO restritas ao mesmo MES.
    u_* devem ser dataframes com colunas ['MES','CENARIO'] sem duplicatas.

    - posicao = 'gerns'  -> <CENARIO_gerns>_<cada de gersim do MES>_<cada de mmgd do MES>
    - posicao = 'gersim' -> <cada de gerns do MES>_<CENARIO_gersim>_<cada de mmgd do MES>
    - posicao = 'mmgd'   -> <cada de gerns do MES>_<cada de gersim do MES>_<CENARIO_mmgd>
    """
    df = df.copy()
    df["_k"] = 1  # chave dummy para cross join simples

    # tabelas de cenários únicos por MES
    g1 = u_gerns.rename(columns={"CENARIO": "_c1"}).assign(_k=1)
    g2 = u_gersim.rename(columns={"CENARIO": "_c2"}).assign(_k=1)
    g3 = u_mmgd.rename(columns={"CENARIO": "_c3"}).assign(_k=1)

    if posicao == "gerns":
        out = (
            df.merge(g2, on=["MES", "_k"], how="inner")
              .merge(g3, on=["MES", "_k"], how="inner")
        )
        out["CENARIO"] = (
            out["CENARIO"].astype(str).fillna("") + "_" +
            out["_c2"].astype(str).fillna("") + "_" +
            out["_c3"].astype(str).fillna("")
        )

    elif posicao == "gersim":
        out = (
            df.merge(g1, on=["MES", "_k"], how="inner")
              .merge(g3, on=["MES", "_k"], how="inner")
        )
        out["CENARIO"] = (
            out["_c1"].astype(str).fillna("") + "_" +
            out["CENARIO"].astype(str).fillna("") + "_" +
            out["_c3"].astype(str).fillna("")
        )

    elif posicao == "mmgd":
        out = (
            df.merge(g1, on=["MES", "_k"], how="inner")
              .merge(g2, on=["MES", "_k"], how="inner")
        )
        out["CENARIO"] = (
            out["_c1"].astype(str).fillna("") + "_" +
            out["_c2"].astype(str).fillna("") + "_" +
            out["CENARIO"].astype(str).fillna("")
        )

    else:
        raise ValueError("posicao deve ser 'gerns', 'gersim' ou 'mmgd'.")

    return out.drop(columns=["_k"] + [c for c in ["_c1", "_c2", "_c3"] if c in out.columns])


def calcular_tabela_pesos_cenarios(
    gerns: pd.DataFrame,
    gersim: pd.DataFrame,
    mmgd: pd.DataFrame
) -> pd.DataFrame | None:
    """
    Calcula a probabilidade conjunta de cada cenário combinado por produto cartesiano
    entre fontes de geração (gerns, gersim, mmgd) para o mesmo CASO e MES.
    
    Retorna um DataFrame com ['CASO', 'MES', 'CENARIO', 'OCORRENCIA_CENARIO'] ou None
    se nenhum dos arquivos contiver a coluna OCORRENCIA_CENARIO.
    """
    has_gerns = "OCORRENCIA_CENARIO" in gerns.columns
    has_gersim = "OCORRENCIA_CENARIO" in gersim.columns
    has_mmgd = "OCORRENCIA_CENARIO" in mmgd.columns

    if not (has_gerns or has_gersim or has_mmgd):
        return None

    todos_casos = pd.Index(
        pd.concat([gerns["CASO"], gersim["CASO"], mmgd["CASO"]], ignore_index=True).drop_duplicates()
    )
    gerns_c = _expandir_casos(gerns, todos_casos)
    gersim_c = _expandir_casos(gersim, todos_casos)
    mmgd_c = _expandir_casos(mmgd, todos_casos)

    def _extrair_u(df_sub, has_col, col_peso):
        cols_id = ["CASO", "MES", "CENARIO"]
        if has_col:
            u = df_sub[cols_id + ["OCORRENCIA_CENARIO"]].drop_duplicates(subset=cols_id).copy()
            u[col_peso] = pd.to_numeric(u["OCORRENCIA_CENARIO"], errors="coerce").fillna(1.0)
            return u[cols_id + [col_peso]]
        else:
            u = df_sub[cols_id].drop_duplicates().copy()
            n_cenarios = u.groupby(["CASO", "MES"], observed=True)["CENARIO"].transform("count")
            u[col_peso] = (1.0 / n_cenarios.replace(0, 1)).astype(np.float32)
            return u[cols_id + [col_peso]]

    u1 = _extrair_u(gerns_c, has_gerns, "_p1").rename(columns={"CENARIO": "_c1"}).assign(_k=1)
    u2 = _extrair_u(gersim_c, has_gersim, "_p2").rename(columns={"CENARIO": "_c2"}).assign(_k=1)
    u3 = _extrair_u(mmgd_c, has_mmgd, "_p3").rename(columns={"CENARIO": "_c3"}).assign(_k=1)

    comb = u1.merge(u2, on=["CASO", "MES", "_k"], how="inner").merge(u3, on=["CASO", "MES", "_k"], how="inner")
    comb["CENARIO"] = (
        comb["_c1"].astype(str).fillna("") + "_" +
        comb["_c2"].astype(str).fillna("") + "_" +
        comb["_c3"].astype(str).fillna("")
    )
    comb["OCORRENCIA_CENARIO"] = (comb["_p1"] * comb["_p2"] * comb["_p3"]).astype(np.float32)

    return comb[["CASO", "MES", "CENARIO", "OCORRENCIA_CENARIO"]].drop_duplicates()


def gera_geracao(gerns: pd.DataFrame, gersim: pd.DataFrame, mmgd: pd.DataFrame) -> pd.DataFrame:
    """
    Combina gerns, gersim e mmgd, garantindo:
      - todos os CASO presentes nos três (duplica onde faltar);
      - expansão de CENARIO restrita ao mesmo MES (sem “vazar” para outros meses);
      - concat final nas colunas pedidas.
    """
    # 1) CASOS
    todos_casos = pd.Index(
        pd.concat([gerns["CASO"], gersim["CASO"], mmgd["CASO"]], ignore_index=True).drop_duplicates()
    )

    gerns_c  = _expandir_casos(gerns,  todos_casos)
    gersim_c = _expandir_casos(gersim, todos_casos)
    mmgd_c   = _expandir_casos(mmgd,   todos_casos)

    # 2) Cenários únicos por MES (para cruzar apenas dentro do mesmo mês)
    u_gerns  = gerns_c[["MES", "CENARIO"]].drop_duplicates()
    u_gersim = gersim_c[["MES", "CENARIO"]].drop_duplicates()
    u_mmgd   = mmgd_c[["MES", "CENARIO"]].drop_duplicates()

    # 3) Expansão por MES
    gerns_e  = _expandir_cenario_por_mes(gerns_c,  "gerns",  u_gerns,  u_gersim, u_mmgd)
    gersim_e = _expandir_cenario_por_mes(gersim_c, "gersim", u_gerns,  u_gersim, u_mmgd)
    mmgd_e   = _expandir_cenario_por_mes(mmgd_c,   "mmgd",   u_gerns,  u_gersim, u_mmgd)

    # 4) Concat e ordena colunas pedidas
    colunas = ["CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS",
               "CENARIO", "FONTE", "Geracao_Min", "Geracao_Max"]

    geracao = pd.concat([gerns_e[colunas], gersim_e[colunas], mmgd_e[colunas]], ignore_index=True)
    return geracao

def ajustar_subsistema_e_somar_sin(geracao: pd.DataFrame) -> pd.DataFrame:
    df = geracao

    # 1) Ajustar SUBSISTEMA baseado no CODSUBS (garante CODSUBS numérico)
    mapa_subs = {1: "SE/CO", 2: "SUL", 3: "NORDESTE", 4: "NORTE", 99: "SIN"}
    df["CODSUBS"] = pd.to_numeric(df["CODSUBS"], errors="coerce").astype("Int64")
    df["SUBSISTEMA"] = df["CODSUBS"].map(mapa_subs).fillna(df["SUBSISTEMA"])

    # 2) Agregar para criar as linhas do SIN (CODSUBS=99) a partir de CODSUBS != 99
    key_cols = ["CASO", "DATA", "ANO", "MES", "HORA", "CENARIO", "FONTE"]

    # garante numérico para somar
    df["Geracao_Min"] = pd.to_numeric(df["Geracao_Min"], errors="coerce").fillna(0.0)
    df["Geracao_Max"] = pd.to_numeric(df["Geracao_Max"], errors="coerce").fillna(0.0)

    agreg = (
        df.loc[df["CODSUBS"].ne(99)]
          .groupby(key_cols, as_index=False, observed=True)[["Geracao_Min", "Geracao_Max"]]
          .sum()
    )
    agreg["CODSUBS"] = 99
    agreg["SUBSISTEMA"] = "SIN"

    # Evitar duplicidades: remove linhas CODSUBS=99 nos mesmos agrupamentos antes de anexar
    if (df["CODSUBS"] == 99).any():
        # cria chave para batimento
        df["_key"] = df[key_cols].astype(str).agg("|".join, axis=1)
        agreg["_key"] = agreg[key_cols].astype(str).agg("|".join, axis=1)
        df = df.loc[~((df["CODSUBS"] == 99) & (df["_key"].isin(agreg["_key"])))]
        df = df.drop(columns="_key", errors="ignore")
        agreg = agreg.drop(columns="_key", errors="ignore")

    # Concat final
    df_out = pd.concat([df, agreg], ignore_index=True)

    # (opcional) ordena colunas na ordem original
    colunas = ["CASO","DATA","ANO","MES","HORA","SUBSISTEMA","CODSUBS","CENARIO","FONTE","Geracao_Min","Geracao_Max"]
    df_out = df_out[colunas]

    return df_out

def gera_base_com_carga_e_limites(
    geracao: pd.DataFrame,
    carga: pd.DataFrame,
    limites: pd.DataFrame
) -> pd.DataFrame:
    """Acrescenta carga e os limites NNE/NE à geração por subsistema."""

    # --- Parte 1: juntar CARGA (inclui PATAMAR) ---
    keys_carga = ["ANO", "MES", "HORA", "CODSUBS"]
    req_carga = keys_carga + ["PERFIL", "VALOR", "PATAMAR"]
    for col in req_carga:
        if col not in carga.columns:
            raise KeyError(f"Coluna '{col}' não encontrada em carga.csv")

    carga_base = (
        carga[req_carga]
        .rename(columns={"PERFIL": "PERFIL_CARGA", "VALOR": "VALOR_CARGA"})
    )

    # merge: multiplica geracao para cada PERFIL_CARGA/PATAMAR da mesma chave
    df = geracao.merge(carga_base, on=keys_carga, how="left")

    # --- Parte 2: transformar e juntar os dois LIMITES por PATAMAR (padrão Versão 6) ---
    limites_base = transforma_limites(limites)
    keys_limites = ["CASO", "ANO", "MES", "PATAMAR"]
    limites_patamar = (
        limites_base.groupby(keys_limites, as_index=False, observed=True)
        .agg({"LIMITE_NNE": "first", "LIMITE_NE": "first"})
    )
    df = df.merge(limites_patamar, on=keys_limites, how="left")

    # Fallback de segurança: caso 'limites' tenha sido previamente fatiado por HORA
    # (ex.: testes unitários ou análises pontuais de uma única hora), recupera pela HORA.
    missing_limit = df[["LIMITE_NNE", "LIMITE_NE"]].isna().any(axis=1)
    if missing_limit.any():
        keys_hora = ["CASO", "ANO", "MES", "HORA"]
        limites_hora = (
            limites_base.groupby(keys_hora, as_index=False, observed=True)
            .agg({"LIMITE_NNE": "first", "LIMITE_NE": "first"})
        )
        fallback = df.loc[missing_limit, keys_hora].merge(
            limites_hora, on=keys_hora, how="left"
        )
        for col in ["LIMITE_NNE", "LIMITE_NE"]:
            current = df.loc[missing_limit, col].to_numpy()
            df.loc[missing_limit, col] = np.where(
                pd.isna(current), fallback[col].to_numpy(), current
            )

    for col in ["LIMITE_NNE", "LIMITE_NE"]:
        if df[col].isna().any():
            raise ValueError(
                f"Não foi encontrado {col} para todas as combinações de carga. "
                "Verifique CASO, ANO, MES, HORA e PATAMAR em limites.csv."
            )

    # --- Organiza colunas e remove PATAMAR (era só apoio) ---
    cols_geracao = [
        "CASO", "DATA", "ANO", "MES", "HORA",
        "SUBSISTEMA", "CODSUBS",
        "CENARIO", "FONTE",
        "Geracao_Min", "Geracao_Max",
    ]
    cols_final = cols_geracao + [
        "PERFIL_CARGA", "VALOR_CARGA", "LIMITE_NNE", "LIMITE_NE"
    ]

    # Mantém a ordem-alvo e depois acrescenta quaisquer colunas extras (exceto PATAMAR)
    cols_final = [c for c in cols_final if c in df.columns] + [
        c for c in df.columns if c not in cols_final and c != "PATAMAR"
    ]

    # Remove PATAMAR antes de retornar
    df = df.drop(columns=["PATAMAR"], errors="ignore")

    return df[cols_final]

def gera_base_aberta(geracao_e_carga_e_limites: pd.DataFrame) -> pd.DataFrame:

    df = geracao_e_carga_e_limites

    # garantir tipos numéricos principais
    df["CODSUBS"] = pd.to_numeric(df["CODSUBS"], errors="coerce").astype("Int64")
    df["Geracao_Min"] = pd.to_numeric(df["Geracao_Min"], errors="coerce").fillna(0.0)
    df["Geracao_Max"] = pd.to_numeric(df["Geracao_Max"], errors="coerce").fillna(0.0)
    df["VALOR_CARGA"] = pd.to_numeric(df["VALOR_CARGA"], errors="coerce").fillna(0.0)
    for col in ["LIMITE_NNE", "LIMITE_NE"]:
        if col not in df.columns:
            raise KeyError(f"Coluna '{col}' não encontrada em geracao_e_carga_e_limites")
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # --- criar CODSUBS 12 (SE+S) e 34 (NE+N) antes do pivot ---

    group_keys = ["CASO", "DATA", "ANO", "MES", "HORA", "CENARIO", "PERFIL_CARGA", "FONTE"]

    agg_dict = {
        "Geracao_Min": "sum",
        "Geracao_Max": "sum",
        "VALOR_CARGA": "sum",
    }
    # Limites não devem ser somados: são iguais para todas as linhas do grupo.
    agg_dict["LIMITE_NNE"] = "first"
    agg_dict["LIMITE_NE"] = "first"

    # CODSUBS 12 = 1 + 2  -> SE+S
    df12 = (
        df[df["CODSUBS"].isin([1, 2])]
        .groupby(group_keys, as_index=False, observed=True)
        .agg(agg_dict)
    )
    df12["CODSUBS"] = 12
    df12["SUBSISTEMA"] = "SE+S"

    # CODSUBS 34 = 3 + 4  -> NE+N
    df34 = (
        df[df["CODSUBS"].isin([3, 4])]
        .groupby(group_keys, as_index=False, observed=True)
        .agg(agg_dict)
    )
    df34["CODSUBS"] = 34
    df34["SUBSISTEMA"] = "NE+N"

    # concatena tudo (originais + agregados 12 e 34)
    df_all = pd.concat([df, df12, df34], ignore_index=True)

    # 2) Pivot por FONTE ⇒ colunas FONTE_MIN e FONTE_MAX
    id_cols = [
        "CASO", "DATA", "ANO", "MES", "HORA",
        "SUBSISTEMA", "CODSUBS", "CENARIO",
        "PERFIL_CARGA", "VALOR_CARGA",
    ]

    for col in id_cols + ["FONTE", "Geracao_Min", "Geracao_Max"]:
        if col not in df_all.columns:
            raise KeyError(f"Coluna '{col}' não encontrada em geracao_e_carga_e_limites")

    # OTIMIZACAO: groupby(...).sum().unstack() em vez de pivot_table(aggfunc="sum").
    # Produz o mesmo resultado (MultiIndex valor x FONTE) de forma significativamente
    # mais rapida que pivot_table.
    tabela = (
        df_all.groupby(id_cols + ["FONTE"], observed=True)[["Geracao_Min", "Geracao_Max"]]
        .sum()
        .unstack("FONTE", fill_value=0.0)
    )

    # Flatten das colunas (MultiIndex -> FONTE_MIN / FONTE_MAX)
    nova_cols = []
    for val_name, fonte in tabela.columns:
        if val_name == "Geracao_Min":
            sufixo = "MIN"
        elif val_name == "Geracao_Max":
            sufixo = "MAX"
        else:
            sufixo = val_name.upper()
        nova_cols.append(f"{fonte}_{sufixo}")

    tabela.columns = nova_cols
    df_base = tabela.reset_index()

    # Anexa os dois limites sem somar (usa o valor já carregado por chave).
    # (sem validate="one_to_one": checagem cara; chaves ja sao unicas apos drop_duplicates)
    df_lim = df_all[id_cols + ["LIMITE_NNE", "LIMITE_NE"]].drop_duplicates(subset=id_cols)
    df_base = df_base.merge(df_lim, on=id_cols, how="left")

    # Garante que todas as colunas esperadas existem (se faltar FONTE, entra como 0)
    expected_cols = [
        "EOL_MIN", "EOL_MAX", "MMGD_MIN", "MMGD_MAX",
        "PCH_MIN", "PCH_MAX", "PCT_MIN", "PCT_MAX",
        "UFV_MIN", "UFV_MAX",
        "UHE_MIN", "UHE_MAX", "UTE_MIN", "UTE_MAX",
    ]
    for col in expected_cols:
        if col not in df_base.columns:
            df_base[col] = 0.0

    # 1) Alterar UHE_MAX 
    # df_base["CODSUBS"] = pd.to_numeric(df_base["CODSUBS"], errors="coerce").astype("Int64")
    # df_base.loc[df_base["CODSUBS"] == 1, "UHE_MAX"] = 37000.0
    # df_base.loc[df_base["CODSUBS"] == 2, "UHE_MAX"] = 14000.0
    # df_base.loc[df_base["CODSUBS"] == 3, "UHE_MAX"] = 7000.0
    # df_base.loc[df_base["CODSUBS"] == 4, "UHE_MAX"] = 18000.0
    # df_base.loc[df_base["CODSUBS"] == 99, "UHE_MAX"] = 76000.0
    # df_base.loc[df_base["CODSUBS"] == 34, "UHE_MAX"] = 25000.0
    # df_base.loc[df_base["CODSUBS"] == 12, "UHE_MAX"] = 51000.0

    return df_base

def calcula_balanco(df: pd.DataFrame) -> pd.DataFrame:
    """
    Etapa 1.1: Balanço de Atendimento da Demanda do SIN e Balanços Elétricos Regionais.
    
    Conforme especificado em 'Algoritmo_curtailment_balanco_demanda - Com ExpNE.txt':
      - Visão Energética (SIN):
          bal_SIN = demandaSIN - gerações previstas (EOL, UFV, PCH, PCT, MMGD)
                               - geração mínima despachável (UHE_MIN, UTE_MIN)
          Se bal_SIN < 0:
              Sobra de geração no SIN -> corte_balSIN = -bal_SIN
              Distribui proporcionalmente à capacidade renovável (EOL_MAX + UFV_MAX)
              entre todas as regiões e agrupamentos (CODSUBS 1, 2, 3, 4, 12, 34),
              gerando as quotas energéticas regionais:
                * corte_balSIN_SSE  (CODSUBS 12: Sul + Sudeste)
                * corte_balSIN_NNE  (CODSUBS 34: Norte + Nordeste)
                * corte_balSIN_NE   (CODSUBS 3:  Nordeste)
                * corte_balSIN_N    (CODSUBS 4:  Norte)
                * corte_balSIN_SE   (CODSUBS 1:  Sudeste/CO)
                * corte_balSIN_S    (CODSUBS 2:  Sul)
      - Visão Elétrica 1 (NNE - CODSUBS 34):
          bal_NNE = demandaNNE + limite_NNE - gerações previstas - despachável mínima
      - Visão Elétrica 2 (NE - CODSUBS 3):
          bal_NE = demandaNE + limite_NE - gerações previstas - despachável mínima
    """
    df_balanco = df.copy()
    df_balanco["CODSUBS"] = pd.to_numeric(df_balanco["CODSUBS"], errors="coerce").astype("Int64")

    cols_num = [
        "VALOR_CARGA",
        "EOL_MAX",
        "MMGD_MAX",
        "PCH_MAX",
        "PCT_MAX",
        "UFV_MAX",
        "UHE_MIN",
        "UTE_MIN",
        "LIMITE_NNE",
        "LIMITE_NE",
    ]
    for col in cols_num:
        if col in df_balanco.columns:
            df_balanco[col] = pd.to_numeric(df_balanco[col], errors="coerce").fillna(0.0)

    # 1) Soma de geração renovável máxima e flexível do ponto
    df_balanco["EOL_MIN"] = np.clip(
        pd.to_numeric(df_balanco.get("EOL_MIN", 0.0), errors="coerce").fillna(0.0),
        0.0,
        df_balanco["EOL_MAX"]
    )
    df_balanco["UFV_MIN"] = np.clip(
        pd.to_numeric(df_balanco.get("UFV_MIN", 0.0), errors="coerce").fillna(0.0),
        0.0,
        df_balanco["UFV_MAX"]
    )
    df_balanco["EOL_MAX+UFV_MAX"] = df_balanco["EOL_MAX"] + df_balanco["UFV_MAX"]
    df_balanco["EOL_UFV_FLEX"] = (
        np.maximum(0.0, df_balanco["EOL_MAX"] - df_balanco["EOL_MIN"])
        + np.maximum(0.0, df_balanco["UFV_MAX"] - df_balanco["UFV_MIN"])
    )

    # 2) BALANCO_ENERGETICO_SIN (CODSUBS == 99)
    df_balanco["BALANCO_ENERGETICO_SIN"] = np.nan
    mask_sin = df_balanco["CODSUBS"] == 99
    df_balanco.loc[mask_sin, "BALANCO_ENERGETICO_SIN"] = (
        df_balanco.loc[mask_sin, "VALOR_CARGA"]
        - df_balanco.loc[mask_sin, "EOL_MAX"]
        - df_balanco.loc[mask_sin, "MMGD_MAX"]
        - df_balanco.loc[mask_sin, "PCH_MAX"]
        - df_balanco.loc[mask_sin, "PCT_MAX"]
        - df_balanco.loc[mask_sin, "UFV_MAX"]
        - df_balanco.loc[mask_sin, "UHE_MIN"]
        - df_balanco.loc[mask_sin, "UTE_MIN"]
    )

    # 3) CORTE_ENERGETICO_AGRUP_SUBS
    # Se BALANCO_ENERGETICO_SIN < 0 no CODSUBS 99, rateia a sobra entre os subsistemas
    # individuais (1, 2, 3, 4) e agrupamentos (12, 34) proporcionalmente ao potencial flexível
    # (EOL_UFV_FLEX) em relação ao total flexível do SIN (EOL_UFV_SIN).
    df_balanco["CORTE_ENERGETICO_AGRUP_SUBS"] = np.nan
    keys_grp = ["CASO", "DATA", "ANO", "MES", "HORA", "CENARIO", "PERFIL_CARGA"]

    sin_neg = df_balanco.loc[
        (df_balanco["CODSUBS"] == 99)
        & (df_balanco["BALANCO_ENERGETICO_SIN"] < 0)
    ].copy()

    if not sin_neg.empty:
        sin_info = sin_neg.set_index(keys_grp)[["BALANCO_ENERGETICO_SIN", "EOL_UFV_FLEX"]].rename(
            columns={"BALANCO_ENERGETICO_SIN": "SALDO_SIN", "EOL_UFV_FLEX": "EOL_UFV_SIN"}
        )

        # Rateio para subsistemas físicos (1, 2, 3, 4) e agrupamentos (12, 34)
        mask_subs = df_balanco["CODSUBS"].isin([1, 2, 3, 4, 12, 34])
        df_subs = df_balanco.loc[mask_subs].copy()
        df_subs["__idx"] = df_subs.index

        df_subs = df_subs.merge(
            sin_info.reset_index(),
            on=keys_grp,
            how="left",
        )

        mask_tem_saldo = df_subs["SALDO_SIN"].notna()
        if mask_tem_saldo.any():
            den = df_subs["EOL_UFV_SIN"]
            peso = np.where(
                den > 0,
                df_subs["EOL_UFV_FLEX"] / den,
                0.0
            )

            df_subs.loc[mask_tem_saldo, "CORTE_ENERGETICO_AGRUP_SUBS"] = (
                df_subs.loc[mask_tem_saldo, "SALDO_SIN"] * peso[mask_tem_saldo]
            )

            idx_target = df_subs.loc[mask_tem_saldo, "__idx"]
            df_balanco.loc[idx_target, "CORTE_ENERGETICO_AGRUP_SUBS"] = (
                df_subs.loc[mask_tem_saldo, "CORTE_ENERGETICO_AGRUP_SUBS"].values
            )

    # 4) BALANCO_ELETRICO_NNE (para CODSUBS == 34 - NE+N)
    df_balanco["BALANCO_ELETRICO_NNE"] = np.nan
    mask_34 = df_balanco["CODSUBS"] == 34
    df_balanco.loc[mask_34, "BALANCO_ELETRICO_NNE"] = (
        df_balanco.loc[mask_34, "VALOR_CARGA"]
        + df_balanco.loc[mask_34, "LIMITE_NNE"]
        - df_balanco.loc[mask_34, "EOL_MAX"]
        - df_balanco.loc[mask_34, "MMGD_MAX"]
        - df_balanco.loc[mask_34, "PCH_MAX"]
        - df_balanco.loc[mask_34, "PCT_MAX"]
        - df_balanco.loc[mask_34, "UFV_MAX"]
        - df_balanco.loc[mask_34, "UHE_MIN"]
        - df_balanco.loc[mask_34, "UTE_MIN"]
    )

    # 5) BALANCO_ELETRICO_NE (para CODSUBS == 3 - NE)
    df_balanco["BALANCO_ELETRICO_NE"] = np.nan
    mask_3 = df_balanco["CODSUBS"] == 3
    df_balanco.loc[mask_3, "BALANCO_ELETRICO_NE"] = (
        df_balanco.loc[mask_3, "VALOR_CARGA"]
        + df_balanco.loc[mask_3, "LIMITE_NE"]
        - df_balanco.loc[mask_3, "EOL_MAX"]
        - df_balanco.loc[mask_3, "MMGD_MAX"]
        - df_balanco.loc[mask_3, "PCH_MAX"]
        - df_balanco.loc[mask_3, "PCT_MAX"]
        - df_balanco.loc[mask_3, "UFV_MAX"]
        - df_balanco.loc[mask_3, "UHE_MIN"]
        - df_balanco.loc[mask_3, "UTE_MIN"]
    )

    return df_balanco


def categoriza_corte(df_balanco: pd.DataFrame) -> pd.DataFrame:
    """
    Etapa 1.2: Categorização do Curtailment em Energético e Confiabilidade.
    
    Implementação estrita das regras de 'Algoritmo_curtailment_balanco_demanda - Com ExpNE.txt':
    
    Definições de entrada:
      corte_balNNE      = max(0, -BALANCO_ELETRICO_NNE)         (CODSUBS 34)
      corte_balNE       = max(0, -BALANCO_ELETRICO_NE)          (CODSUBS 3)
      corte_balSIN      = max(0, -BALANCO_ENERGETICO_SIN)       (CODSUBS 99)
      corte_balSIN_SSE  = max(0, -CORTE_ENERGETICO_AGRUP_SUBS)  (CODSUBS 12)
      corte_balSIN_NNE  = max(0, -CORTE_ENERGETICO_AGRUP_SUBS)  (CODSUBS 34)
      corte_balSIN_NE   = max(0, -CORTE_ENERGETICO_AGRUP_SUBS)  (CODSUBS 3)
      corte_balSIN_NSSE = max(0, corte_balSIN - corte_balSIN_NE)
      corte_ele_NE      = max(corte_balNNE, corte_balNE)
    
    Estrutura de Decisão:
      if corte_balNNE > corte_balNE: (Ramo 1: Restrição Elétrica NNE é Determinante)
          (1) Se corte_balSIN_NNE >= corte_ele_NE:
                corte_conf = 0
                corte_en   = corte_balSIN
                corte_SSE  = corte_balSIN_SSE
                corte_NNE  = corte_balSIN_NNE
          (2) Se corte_balSIN_NNE < corte_ele_NE:
                corte_conf = corte_ele_NE - corte_balSIN_NNE
                corte_SSE  = max(0, corte_balSIN_SSE - corte_conf)
                corte_en   = corte_balSIN_NNE + corte_SSE
                corte_NNE  = corte_balSIN_NNE + corte_conf
                
      else: (Ramo 2: Restrição Elétrica NE é Determinante)
          (1) Se corte_balSIN_NE >= corte_ele_NE:
                corte_conf = 0
                corte_en   = corte_balSIN
                corte_NSSE = corte_balSIN_NSSE
                corte_NE   = corte_balSIN_NE
          (2) Se corte_balSIN_NE < corte_ele_NE:
                corte_conf = corte_ele_NE - corte_balSIN_NE
                corte_NSSE = max(0, corte_balSIN_NSSE - corte_conf)
                corte_en   = corte_balSIN_NE + corte_NSSE
                corte_NE   = corte_balSIN_NE + corte_conf
    """
    keys = ["CASO", "DATA", "ANO", "MES", "HORA", "CENARIO", "PERFIL_CARGA"]

    df_work = df_balanco.copy()
    df_work["CODSUBS"] = pd.to_numeric(df_work["CODSUBS"], errors="coerce").astype("Int64")

    # --- 1) Coleta de dados por subsistema/agrupamento ---

    # SIN (CODSUBS 99 - energético)
    df_sin = df_work.loc[df_work["CODSUBS"] == 99, keys + ["SUBSISTEMA", "CODSUBS", "BALANCO_ENERGETICO_SIN"]]

    # NNE (CODSUBS 34 - elétrico e energético)
    df_nne_el = df_work.loc[df_work["CODSUBS"] == 34, keys + ["BALANCO_ELETRICO_NNE"]]
    df_nne_en = df_work.loc[df_work["CODSUBS"] == 34, keys + ["CORTE_ENERGETICO_AGRUP_SUBS"]].rename(
        columns={"CORTE_ENERGETICO_AGRUP_SUBS": "CORTE_NNE_EN"}
    )

    # NE (CODSUBS 3 - elétrico e energético)
    df_ne_el = df_work.loc[df_work["CODSUBS"] == 3, keys + ["BALANCO_ELETRICO_NE"]]
    df_ne_en = df_work.loc[df_work["CODSUBS"] == 3, keys + ["CORTE_ENERGETICO_AGRUP_SUBS"]].rename(
        columns={"CORTE_ENERGETICO_AGRUP_SUBS": "CORTE_NE_EN"}
    )

    # SSE (CODSUBS 12 - energético)
    df_sse_en = df_work.loc[df_work["CODSUBS"] == 12, keys + ["CORTE_ENERGETICO_AGRUP_SUBS"]].rename(
        columns={"CORTE_ENERGETICO_AGRUP_SUBS": "CORTE_SSE_EN"}
    )

    # --- 2) Consolidação na base horária ---
    base = df_sin.merge(df_nne_el, on=keys, how="left")
    base = base.merge(df_nne_en, on=keys, how="left")
    base = base.merge(df_ne_el, on=keys, how="left")
    base = base.merge(df_ne_en, on=keys, how="left")
    base = base.merge(df_sse_en, on=keys, how="left")

    for col in ["BALANCO_ELETRICO_NNE", "BALANCO_ELETRICO_NE", "BALANCO_ENERGETICO_SIN",
                "CORTE_SSE_EN", "CORTE_NNE_EN", "CORTE_NE_EN"]:
        if col in base.columns:
            base[col] = pd.to_numeric(base[col], errors="coerce").fillna(0.0)

    # Grandezas de balanço positivas (>= 0)
    corte_balNNE      = np.where(base["BALANCO_ELETRICO_NNE"]   < 0, -base["BALANCO_ELETRICO_NNE"], 0.0)
    corte_balNE       = np.where(base["BALANCO_ELETRICO_NE"]    < 0, -base["BALANCO_ELETRICO_NE"], 0.0)
    corte_balSIN      = np.where(base["BALANCO_ENERGETICO_SIN"] < 0, -base["BALANCO_ENERGETICO_SIN"], 0.0)
    corte_balSIN_SSE  = np.where(base["CORTE_SSE_EN"]           < 0, -base["CORTE_SSE_EN"], 0.0)
    corte_balSIN_NNE  = np.where(base["CORTE_NNE_EN"]           < 0, -base["CORTE_NNE_EN"], 0.0)
    corte_balSIN_NE   = np.where(base["CORTE_NE_EN"]            < 0, -base["CORTE_NE_EN"], 0.0)
    corte_balSIN_NSSE = np.maximum(0.0, corte_balSIN - corte_balSIN_NE)

    corte_ele_NE = np.maximum(corte_balNNE, corte_balNE)

    # --- 3) Vetores de saída de categorização ---
    n = len(base)
    corte_conf     = np.zeros(n, dtype=float)
    corte_en       = np.zeros(n, dtype=float)
    corte_SSE      = np.zeros(n, dtype=float)
    corte_NNE      = np.zeros(n, dtype=float)
    corte_NE       = np.zeros(n, dtype=float)
    corte_NSSE     = np.zeros(n, dtype=float)
    corte_NNE_conf = np.zeros(n, dtype=float)
    corte_NNE_en   = np.zeros(n, dtype=float)
    corte_NE_conf  = np.zeros(n, dtype=float)
    corte_NE_en    = np.zeros(n, dtype=float)

    corte_conf_por_nne = np.maximum(0.0, corte_balNNE - corte_balSIN_NNE)
    corte_conf_por_ne  = np.maximum(0.0, corte_balNE - corte_balSIN_NE)

    limite_determinante = np.full(n, "NENHUM", dtype=object)

    # Ramo 1: NNE determinante (corte_balNNE > corte_balNE)
    mask_nne_dom = corte_balNNE > corte_balNE
    limite_determinante[mask_nne_dom & (corte_balNNE > 0)] = "NNE"

    # Caso 1.1: Quota energética do NNE cobre a necessidade elétrica do NNE
    m1_1 = mask_nne_dom & (corte_balSIN_NNE >= corte_balNNE)
    corte_conf[m1_1]     = 0.0
    corte_en[m1_1]       = corte_balSIN[m1_1]
    corte_SSE[m1_1]      = corte_balSIN_SSE[m1_1]
    corte_NNE[m1_1]      = corte_balSIN_NNE[m1_1]
    corte_NE[m1_1]       = corte_balSIN_NE[m1_1]
    corte_NSSE[m1_1]     = corte_balSIN_NSSE[m1_1]
    corte_NNE_conf[m1_1] = 0.0
    corte_NNE_en[m1_1]   = corte_balSIN_NNE[m1_1]
    corte_NE_conf[m1_1]  = 0.0
    corte_NE_en[m1_1]    = corte_balSIN_NE[m1_1]

    # Caso 1.2: Necessidade elétrica do NNE excede a quota energética do NNE
    m1_2 = mask_nne_dom & (corte_balSIN_NNE < corte_balNNE)
    corte_conf[m1_2]     = corte_balNNE[m1_2] - corte_balSIN_NNE[m1_2]
    corte_SSE[m1_2]      = np.maximum(0.0, corte_balSIN_SSE[m1_2] - corte_conf[m1_2])
    corte_en[m1_2]       = corte_balSIN_NNE[m1_2] + corte_SSE[m1_2]
    corte_NNE[m1_2]      = corte_balSIN_NNE[m1_2] + corte_conf[m1_2]
    corte_NNE_conf[m1_2] = corte_conf[m1_2]
    corte_NNE_en[m1_2]   = corte_balSIN_NNE[m1_2]
    corte_NE[m1_2]       = corte_balSIN_NE[m1_2]
    corte_NSSE[m1_2]     = np.maximum(0.0, corte_balSIN_NSSE[m1_2] - corte_conf[m1_2])
    corte_NE_conf[m1_2]  = 0.0
    corte_NE_en[m1_2]    = corte_balSIN_NE[m1_2]

    # Ramo 2: NE determinante (corte_balNE >= corte_balNNE)
    mask_ne_dom = ~mask_nne_dom
    limite_determinante[mask_ne_dom & (corte_balNE > 0)] = "NE"

    # Caso 2.1: Quota energética do NE cobre a necessidade elétrica do NE
    m2_1 = mask_ne_dom & (corte_balSIN_NE >= corte_balNE)
    corte_conf[m2_1]     = 0.0
    corte_en[m2_1]       = corte_balSIN[m2_1]
    corte_NSSE[m2_1]     = corte_balSIN_NSSE[m2_1]
    corte_NE[m2_1]       = corte_balSIN_NE[m2_1]
    corte_SSE[m2_1]      = corte_balSIN_SSE[m2_1]
    corte_NNE[m2_1]      = corte_balSIN_NNE[m2_1]
    corte_NE_conf[m2_1]  = 0.0
    corte_NE_en[m2_1]    = corte_balSIN_NE[m2_1]
    corte_NNE_conf[m2_1] = 0.0
    corte_NNE_en[m2_1]   = corte_balSIN_NNE[m2_1]

    # Caso 2.2: Necessidade elétrica do NE excede a quota energética do NE
    m2_2 = mask_ne_dom & (corte_balSIN_NE < corte_balNE)
    corte_conf[m2_2]     = corte_balNE[m2_2] - corte_balSIN_NE[m2_2]
    corte_NSSE[m2_2]     = np.maximum(0.0, corte_balSIN_NSSE[m2_2] - corte_conf[m2_2])
    corte_en[m2_2]       = corte_balSIN_NE[m2_2] + corte_NSSE[m2_2]
    corte_NE[m2_2]       = corte_balSIN_NE[m2_2] + corte_conf[m2_2]
    corte_NE_conf[m2_2]  = corte_conf[m2_2]
    corte_NE_en[m2_2]    = corte_balSIN_NE[m2_2]
    corte_SSE[m2_2]      = np.maximum(0.0, corte_balSIN_SSE[m2_2] - corte_conf[m2_2])
    corte_NNE[m2_2]      = corte_balSIN_NNE[m2_2] + corte_conf[m2_2]
    corte_NNE_conf[m2_2] = 0.0
    corte_NNE_en[m2_2]   = corte_balSIN_NNE[m2_2]

    # --- 4) Montagem do DataFrame de cortes categorizados ---
    base["corte_en"]            = corte_en
    base["corte_conf"]          = corte_conf
    base["corte_SSE"]           = corte_SSE
    base["corte_NNE"]           = corte_NNE
    base["corte_NE"]            = corte_NE
    base["corte_NSSE"]          = corte_NSSE
    base["corte_NNE_conf"]      = corte_NNE_conf
    base["corte_NNE_en"]        = corte_NNE_en
    base["corte_NE_conf"]       = corte_NE_conf
    base["corte_NE_en"]         = corte_NE_en
    base["corte_balNE"]         = corte_balNE
    base["CORTE_CONF_POR_NNE"]  = corte_conf_por_nne
    base["CORTE_CONF_POR_NE"]   = corte_conf_por_ne
    base["LIMITE_DETERMINANTE"] = limite_determinante

    cols_out = [
        "CASO", "DATA", "ANO", "MES", "HORA",
        "CENARIO", "PERFIL_CARGA",
        "corte_en", "corte_conf", "corte_SSE", "corte_NNE",
        "corte_NE", "corte_NSSE",
        "corte_NNE_conf", "corte_NNE_en",
        "corte_NE_conf", "corte_NE_en",
        "corte_balNE",
        "CORTE_CONF_POR_NNE", "CORTE_CONF_POR_NE",
        "LIMITE_DETERMINANTE",
    ]

    df_corte_categorizado = base[cols_out].copy().drop_duplicates()
    return df_corte_categorizado


def aplica_corte(df_base: pd.DataFrame, df_corte_categorizado: pd.DataFrame) -> pd.DataFrame:
    """
    Etapa 1.3: Aplicação dos Cortes aos Subsistemas Físicos e Fontes Renováveis (EOL / UFV).
    
    Recebe:
      - df_base: base aberta horária por CASO, DATA, ANO, MES, HORA, SUBSISTEMA, CODSUBS, CENARIO, PERFIL_CARGA...
      - df_corte_categorizado: saída da função categoriza_corte
    
    Regras de Rateio:
      1) Ramo NNE Determinante (NNE ou NENHUM):
         - CODSUBS 1 e 2 (SE e Sul): rateiam corte_SSE proporcionalmente à geração EOL+UFV entre eles.
         - CODSUBS 3 e 4 (NE e Norte): rateiam corte_NNE_en e corte_NNE_conf proporcionalmente à geração EOL+UFV entre eles.
      2) Ramo NE Determinante:
         - CODSUBS 3 (NE): recebe diretamente corte_NE_en, corte_NE_conf e corte_NE.
         - CODSUBS 1, 2 e 4 (SE, Sul e Norte): rateiam corte_NSSE proporcionalmente à geração EOL+UFV entre os três subsistemas.
      3) Aplicação em EOL e UFV:
         - Cada subsistema reduz EOL e UFV proporcionalmente às suas disponibilidades máximas (EOL_MAX, UFV_MAX).
      4) Reconciliação dos Agregados (Consistência Bottom-Up):
         - CODSUBS 12 = CODSUBS 1 + 2
         - CODSUBS 34 = CODSUBS 3 + 4
         - CODSUBS 99 = CODSUBS 12 + 34
    """
    keys = ["CASO", "DATA", "ANO", "MES", "HORA", "CENARIO", "PERFIL_CARGA"]
    keys_grp = keys

    df_base_work = df_base.copy()
    df_base_work["CODSUBS"] = pd.to_numeric(df_base_work["CODSUBS"], errors="coerce").astype("Int64")

    # 1) Merge dos cortes categorizados na base completa
    corte_cols = [
        col for col in [
            "corte_en", "corte_conf", "corte_SSE", "corte_NNE",
            "corte_NE", "corte_NSSE",
            "corte_NNE_conf", "corte_NNE_en",
            "corte_NE_conf", "corte_NE_en",
            "corte_balNE",
            "CORTE_CONF_POR_NNE", "CORTE_CONF_POR_NE",
            "LIMITE_DETERMINANTE",
        ] if col in df_corte_categorizado.columns
    ]
    df_merged = df_base_work.merge(
        df_corte_categorizado[keys + corte_cols],
        on=keys,
        how="left",
        suffixes=("", "_src")
    )

    # Inicializar colunas de corte do subsistema
    df_merged["corte_total"] = 0.0
    df_merged["corte_en"]    = 0.0
    df_merged["corte_conf"]  = 0.0

    # Máscaras dos subsistemas e agrupamentos
    mask_sse = df_merged["CODSUBS"] == 12
    mask_nne = df_merged["CODSUBS"] == 34
    mask_sin = df_merged["CODSUBS"] == 99
    mask_ne  = df_merged["CODSUBS"] == 3

    # Identificar decisão NNE vs NE
    is_nne_branch = (df_merged["LIMITE_DETERMINANTE"] == "NNE") | (df_merged["LIMITE_DETERMINANTE"] == "NENHUM")

    # Capacidade renovável do subsistema (bruta e flexível curtável)
    df_merged["EOL_UFV_MAX"] = (
        pd.to_numeric(df_merged.get("EOL_MAX", 0.0), errors="coerce").fillna(0.0)
        + pd.to_numeric(df_merged.get("UFV_MAX", 0.0), errors="coerce").fillna(0.0)
    )
    eol_min_m = np.clip(
        pd.to_numeric(df_merged.get("EOL_MIN", 0.0), errors="coerce").fillna(0.0),
        0.0,
        df_merged["EOL_MAX"]
    )
    ufv_min_m = np.clip(
        pd.to_numeric(df_merged.get("UFV_MIN", 0.0), errors="coerce").fillna(0.0),
        0.0,
        df_merged["UFV_MAX"]
    )
    df_merged["EOL_UFV_FLEX"] = (
        np.maximum(0.0, df_merged["EOL_MAX"] - eol_min_m)
        + np.maximum(0.0, df_merged["UFV_MAX"] - ufv_min_m)
    )

    # --- A) Distribuição para CODSUBS 1 e 2 no Ramo NNE (a partir de corte_SSE) ---
    df_sse = df_merged.loc[mask_sse, keys_grp + ["corte_SSE"]].rename(
        columns={"corte_SSE": "corte_SSE_grp"}
    )
    df_merged = df_merged.merge(df_sse, on=keys_grp, how="left")

    mask12subs = df_merged["CODSUBS"].isin([1, 2])
    mask_valid_12_nne = mask12subs & is_nne_branch & df_merged["corte_SSE_grp"].notna()

    if mask_valid_12_nne.any():
        tmp = df_merged.loc[
            mask_valid_12_nne,
            keys_grp + ["CODSUBS", "EOL_UFV_MAX", "EOL_UFV_FLEX", "corte_SSE_grp"]
        ].copy()
        tmp["__idx"] = tmp.index

        tmp["sum_flex"] = tmp.groupby(keys_grp, observed=True)["EOL_UFV_FLEX"].transform("sum")
        tmp["sum_max"] = tmp.groupby(keys_grp, observed=True)["EOL_UFV_MAX"].transform("sum")
        tmp["n_subs"] = tmp.groupby(keys_grp, observed=True)["CODSUBS"].transform("count")

        tmp["peso"] = np.where(
            tmp["sum_flex"] > 0,
            tmp["EOL_UFV_FLEX"] / tmp["sum_flex"],
            np.where(tmp["sum_max"] > 0, tmp["EOL_UFV_MAX"] / tmp["sum_max"], 1.0 / tmp["n_subs"].replace(0, np.nan))
        )

        valor_corte = tmp["corte_SSE_grp"] * tmp["peso"]
        df_merged.loc[tmp["__idx"], "corte_total"] = valor_corte
        df_merged.loc[tmp["__idx"], "corte_en"]    = valor_corte
        df_merged.loc[tmp["__idx"], "corte_conf"]  = 0.0

    # --- B) Distribuição para CODSUBS 3 e 4 no Ramo NNE (a partir de corte_NNE_en e corte_NNE_conf) ---
    df_nne_en_grp = df_merged.loc[mask_nne, keys_grp + ["corte_NNE_en", "corte_NNE_conf", "corte_NNE"]].rename(
        columns={
            "corte_NNE_en": "corte_NNE_en_grp",
            "corte_NNE_conf": "corte_NNE_conf_grp",
            "corte_NNE": "corte_NNE_grp",
        }
    )
    df_merged = df_merged.merge(df_nne_en_grp, on=keys_grp, how="left")

    mask34subs = df_merged["CODSUBS"].isin([3, 4])
    mask_valid_34_nne = mask34subs & is_nne_branch & df_merged["corte_NNE_grp"].notna()

    if mask_valid_34_nne.any():
        cols_b = keys_grp + [
            "CODSUBS", "EOL_UFV_MAX", "EOL_UFV_FLEX",
            "corte_NNE_en_grp", "corte_NNE_conf_grp", "corte_NNE_grp"
        ]
        for col_opt in ["corte_balNE", "corte_NE_en", "CORTE_CONF_POR_NE"]:
            if col_opt in df_merged.columns:
                cols_b.append(col_opt)

        tmp2 = df_merged.loc[mask_valid_34_nne, cols_b].copy()
        tmp2["__idx"] = tmp2.index

        tmp2["sum_flex"] = tmp2.groupby(keys_grp, observed=True)["EOL_UFV_FLEX"].transform("sum")
        tmp2["sum_max"] = tmp2.groupby(keys_grp, observed=True)["EOL_UFV_MAX"].transform("sum")
        tmp2["n_subs"] = tmp2.groupby(keys_grp, observed=True)["CODSUBS"].transform("count")

        tmp2["peso"] = np.where(
            tmp2["sum_flex"] > 0,
            tmp2["EOL_UFV_FLEX"] / tmp2["sum_flex"],
            np.where(tmp2["sum_max"] > 0, tmp2["EOL_UFV_MAX"] / tmp2["sum_max"], 1.0 / tmp2["n_subs"].replace(0, np.nan))
        )

        corte_tent_tot  = tmp2["corte_NNE_grp"] * tmp2["peso"]
        corte_tent_en   = tmp2["corte_NNE_en_grp"] * tmp2["peso"]
        corte_tent_conf = tmp2["corte_NNE_conf_grp"] * tmp2["peso"]

        # Necessidade elétrica local do Nordeste (CODSUBS 3) para respeitar LIMITE_NE
        if "corte_balNE" in tmp2.columns:
            req_ne = pd.to_numeric(tmp2["corte_balNE"], errors="coerce").fillna(0.0)
        else:
            req_ne = (
                pd.to_numeric(tmp2.get("corte_NE_en", 0.0), errors="coerce").fillna(0.0)
                + pd.to_numeric(tmp2.get("CORTE_CONF_POR_NE", 0.0), errors="coerce").fillna(0.0)
            )

        # Déficit do NE caso a cota proporcional seja inferior à restrição da fronteira do NE
        tmp2["_shortfall_ne"] = np.where(
            tmp2["CODSUBS"] == 3,
            np.maximum(0.0, req_ne - corte_tent_tot),
            0.0
        )
        transfer_needed = tmp2.groupby(keys_grp, observed=True)["_shortfall_ne"].transform("max")

        # Disponibilidade de corte no Norte (CODSUBS 4) para redistribuição mútua dentro do NNE
        tmp2["_avail_norte"] = np.where(
            tmp2["CODSUBS"] == 4,
            corte_tent_tot,
            0.0
        )
        avail_norte = tmp2.groupby(keys_grp, observed=True)["_avail_norte"].transform("max")

        # Margem flexível do NE para absorver corte sem violar pisos técnicos (Geração Tipo III)
        tmp2["_flex_ne"] = np.where(
            tmp2["CODSUBS"] == 3,
            np.maximum(0.0, tmp2["EOL_UFV_FLEX"] - corte_tent_tot),
            0.0
        )
        flex_ne = tmp2.groupby(keys_grp, observed=True)["_flex_ne"].transform("max")

        # Transferência conservativa: elimina a violação do NE e mantém o total N+NE estritamente inalterado
        actual_transfer = np.minimum(transfer_needed, np.minimum(avail_norte, flex_ne))

        # Alocação final CODSUBS 3 (NE): recebe o incremento necessário
        is_ne = tmp2["CODSUBS"] == 3
        corte_tot_final = np.where(is_ne, corte_tent_tot + actual_transfer, corte_tent_tot - actual_transfer)

        # No NE, o acréscimo é categorizado como confiabilidade (restrição elétrica de transmissão)
        corte_conf_final = np.where(is_ne, corte_tent_conf + actual_transfer, 0.0)
        corte_en_final   = np.where(is_ne, corte_tent_en, 0.0)

        # No Norte (CODSUBS 4), a redução compensatória abate primeiro confiabilidade e depois energético
        is_norte = tmp2["CODSUBS"] == 4
        reducao_conf_norte = np.minimum(corte_tent_conf, actual_transfer)
        reducao_en_norte   = actual_transfer - reducao_conf_norte
        corte_conf_final   = np.where(is_norte, corte_tent_conf - reducao_conf_norte, corte_conf_final)
        corte_en_final     = np.where(is_norte, corte_tent_en - reducao_en_norte, corte_en_final)

        df_merged.loc[tmp2["__idx"], "corte_en"]    = corte_en_final
        df_merged.loc[tmp2["__idx"], "corte_conf"]  = corte_conf_final
        df_merged.loc[tmp2["__idx"], "corte_total"] = corte_tot_final

    # --- C) Distribuição no Ramo NE Determinante ---
    mask_valid_ne_branch = ~is_nne_branch

    # C.1) CODSUBS 3 (NE) recebe diretamente de corte_NE
    mask_3_ne = mask_ne & mask_valid_ne_branch
    if mask_3_ne.any():
        df_merged.loc[mask_3_ne, "corte_en"]    = df_merged.loc[mask_3_ne, "corte_NE_en"]
        df_merged.loc[mask_3_ne, "corte_conf"]  = df_merged.loc[mask_3_ne, "corte_NE_conf"]
        df_merged.loc[mask_3_ne, "corte_total"] = df_merged.loc[mask_3_ne, "corte_NE"]

    # C.2) CODSUBS 1, 2 e 4 recebem sua fatia de corte_NSSE
    mask_124_subs = df_merged["CODSUBS"].isin([1, 2, 4]) & mask_valid_ne_branch
    if mask_124_subs.any():
        tmp_nsse = df_merged.loc[
            mask_124_subs,
            keys_grp + ["CODSUBS", "EOL_UFV_MAX", "EOL_UFV_FLEX", "corte_NSSE"]
        ].copy()
        tmp_nsse["__idx"] = tmp_nsse.index

        tmp_nsse["sum_flex"] = tmp_nsse.groupby(keys_grp, observed=True)["EOL_UFV_FLEX"].transform("sum")
        tmp_nsse["sum_max"] = tmp_nsse.groupby(keys_grp, observed=True)["EOL_UFV_MAX"].transform("sum")
        tmp_nsse["n_subs"] = tmp_nsse.groupby(keys_grp, observed=True)["CODSUBS"].transform("count")

        tmp_nsse["peso"] = np.where(
            tmp_nsse["sum_flex"] > 0,
            tmp_nsse["EOL_UFV_FLEX"] / tmp_nsse["sum_flex"],
            np.where(tmp_nsse["sum_max"] > 0, tmp_nsse["EOL_UFV_MAX"] / tmp_nsse["sum_max"], 1.0 / tmp_nsse["n_subs"].replace(0, np.nan))
        )

        corte_aloc_nsse = tmp_nsse["corte_NSSE"] * tmp_nsse["peso"]

        # Subsistema 4 (Norte):
        mask_4_idx = tmp_nsse["CODSUBS"] == 4
        if mask_4_idx.any():
            idx_4 = tmp_nsse.loc[mask_4_idx, "__idx"]
            df_merged.loc[idx_4, "corte_en"]    = corte_aloc_nsse[mask_4_idx]
            df_merged.loc[idx_4, "corte_conf"]  = 0.0
            df_merged.loc[idx_4, "corte_total"] = corte_aloc_nsse[mask_4_idx]

        # Subsistemas 1 e 2 (Sudeste e Sul):
        mask_12_idx = tmp_nsse["CODSUBS"].isin([1, 2])
        if mask_12_idx.any():
            idx_12 = tmp_nsse.loc[mask_12_idx, "__idx"]
            df_merged.loc[idx_12, "corte_en"]    = corte_aloc_nsse[mask_12_idx]
            df_merged.loc[idx_12, "corte_conf"]  = 0.0
            df_merged.loc[idx_12, "corte_total"] = corte_aloc_nsse[mask_12_idx]

    # Limpeza de colunas auxiliares de merge intermediário
    aux_drop = [c for c in df_merged.columns if c.endswith("_src") or c in [
        "EOL_UFV_MAX", "EOL_UFV_FLEX", "corte_SSE_grp", "corte_NNE_en_grp", "corte_NNE_conf_grp", "corte_NNE_grp", "corte_balNE"
    ]]
    df_merged = df_merged.drop(columns=aux_drop, errors="ignore")

    # ------------------------------------------------------------------
    # 2) Aplicação física aos potenciais EOL e UFV respeitando pisos (EOL_MIN, UFV_MIN)
    # ------------------------------------------------------------------
    eol_min = pd.to_numeric(df_merged.get("EOL_MIN", 0.0), errors="coerce").fillna(0.0).astype(float)
    ufv_min = pd.to_numeric(df_merged.get("UFV_MIN", 0.0), errors="coerce").fillna(0.0).astype(float)
    eol_max = pd.to_numeric(df_merged.get("EOL_MAX", 0.0), errors="coerce").fillna(0.0).astype(float)
    ufv_max = pd.to_numeric(df_merged.get("UFV_MAX", 0.0), errors="coerce").fillna(0.0).astype(float)

    eol_min = np.clip(eol_min, 0.0, eol_max)
    ufv_min = np.clip(ufv_min, 0.0, ufv_max)

    df_merged["EOL_CORTADO"] = eol_max.copy()
    df_merged["UFV_CORTADO"] = ufv_max.copy()

    margem_eol = np.maximum(0.0, eol_max - eol_min)
    margem_ufv = np.maximum(0.0, ufv_max - ufv_min)
    denom = margem_eol + margem_ufv

    # Salvaguarda física: o corte em EOL e UFV centralizado não pode exceder o potencial flexível disponível.
    # O excedente incurtável de cada subsistema (quando as usinas atingem seus pisos mínimos ou quando
    # a margem renovável é nula) é apurado diretamente como CORTE DIST, preservando a conciliação nativa.
    corte_req = df_merged["corte_total"].fillna(0.0).astype(float)
    df_merged["CORTE DIST"] = np.maximum(0.0, corte_req - denom)
    corte_efetivo = np.minimum(corte_req, np.maximum(0.0, denom))

    # Fator de escala para repartir corte_efetivo entre corte_en e corte_conf proporcionalmente
    tem_corte = corte_req > 0
    fator_ajuste = np.where(tem_corte, corte_efetivo / df_merged["corte_total"].replace(0.0, np.nan), 1.0)
    df_merged["corte_en"] = (df_merged["corte_en"].fillna(0.0) * fator_ajuste).fillna(0.0)
    df_merged["corte_conf"] = (df_merged["corte_conf"].fillna(0.0) * fator_ajuste).fillna(0.0)
    df_merged["corte_total"] = corte_efetivo

    # Repartição do corte efetivo entre EOL e UFV proporcional às suas margens flexíveis
    mask_div = (corte_efetivo > 0) & (denom > 0)
    frac_eol = np.where(mask_div, margem_eol / denom.replace(0.0, np.nan), 0.0)
    frac_ufv = np.where(mask_div, margem_ufv / denom.replace(0.0, np.nan), 0.0)

    corte_eol = corte_efetivo * frac_eol
    corte_ufv = corte_efetivo * frac_ufv

    df_merged["EOL_CORTADO"] = np.clip(
        eol_max.to_numpy() - corte_eol.to_numpy(),
        eol_min.to_numpy(),
        eol_max.to_numpy(),
    )
    df_merged["UFV_CORTADO"] = np.clip(
        ufv_max.to_numpy() - corte_ufv.to_numpy(),
        ufv_min.to_numpy(),
        ufv_max.to_numpy(),
    )

    # ------------------------------------------------------------------
    # 3) Reconciliação dos Agregados (12 = 1 + 2; 34 = 3 + 4; 99 = 12 + 34)
    # ------------------------------------------------------------------
    cols_reconciliar = ["EOL_CORTADO", "UFV_CORTADO", "corte_total", "corte_en", "corte_conf", "CORTE DIST"]

    # Reconciliação do SSE (CODSUBS 12 = soma de 1 e 2)
    soma_12 = (
        df_merged[df_merged["CODSUBS"].isin([1, 2])]
        .groupby(keys_grp, as_index=False, observed=True)[cols_reconciliar]
        .sum()
        .rename(columns={c: f"__{c}_12" for c in cols_reconciliar})
    )
    df_merged = df_merged.merge(soma_12, on=keys_grp, how="left")
    m12 = df_merged["CODSUBS"] == 12
    for c in cols_reconciliar:
        df_merged.loc[m12, c] = df_merged.loc[m12, f"__{c}_12"].values
    df_merged = df_merged.drop(columns=[f"__{c}_12" for c in cols_reconciliar], errors="ignore")

    # Reconciliação do NNE (CODSUBS 34 = soma de 3 e 4)
    soma_34 = (
        df_merged[df_merged["CODSUBS"].isin([3, 4])]
        .groupby(keys_grp, as_index=False, observed=True)[cols_reconciliar]
        .sum()
        .rename(columns={c: f"__{c}_34" for c in cols_reconciliar})
    )
    df_merged = df_merged.merge(soma_34, on=keys_grp, how="left")
    m34 = df_merged["CODSUBS"] == 34
    for c in cols_reconciliar:
        df_merged.loc[m34, c] = df_merged.loc[m34, f"__{c}_34"].values
    df_merged = df_merged.drop(columns=[f"__{c}_34" for c in cols_reconciliar], errors="ignore")

    # Reconciliação do SIN (CODSUBS 99 = soma de 12 e 34)
    soma_99 = (
        df_merged[df_merged["CODSUBS"].isin([12, 34])]
        .groupby(keys_grp, as_index=False, observed=True)[cols_reconciliar]
        .sum()
        .rename(columns={c: f"__{c}_99" for c in cols_reconciliar})
    )
    df_merged = df_merged.merge(soma_99, on=keys_grp, how="left")
    m99 = df_merged["CODSUBS"] == 99
    for c in cols_reconciliar:
        df_merged.loc[m99, c] = df_merged.loc[m99, f"__{c}_99"].values
    df_merged = df_merged.drop(columns=[f"__{c}_99" for c in cols_reconciliar], errors="ignore")

    # Diagnósticos agregados nas linhas a que se referem
    diag_cols = ["corte_SSE", "corte_NNE", "corte_NNE_en", "corte_NNE_conf", "corte_NE", "corte_NSSE"]
    for col in diag_cols:
        if col not in df_merged.columns:
            df_merged[col] = 0.0
        df_merged[col] = df_merged[col].astype(float)

    df_merged.loc[m12, "corte_SSE"] = df_merged.loc[m12, "corte_total"].to_numpy()
    df_merged.loc[m34, "corte_NNE"] = df_merged.loc[m34, "corte_total"].to_numpy()
    df_merged.loc[m34, "corte_NNE_en"] = df_merged.loc[m34, "corte_en"].to_numpy()
    df_merged.loc[m34, "corte_NNE_conf"] = df_merged.loc[m34, "corte_conf"].to_numpy()
    df_merged.loc[mask_ne, "corte_NE"] = df_merged.loc[mask_ne, "corte_total"].to_numpy()

    return df_merged


def recalcula_balanco(df_base_com_corte: pd.DataFrame) -> pd.DataFrame:
    """
    Etapa 1.4: Recalcula os balanços elétricos e energéticos após aplicação do corte.
    
    Recebe df_base_com_corte e reavalia os 3 balanços utilizando EOL_CORTADO e UFV_CORTADO:
      1) BALANCO_ENERGETICO_SIN (CODSUBS 99)
      2) BALANCO_ELETRICO_NNE (CODSUBS 34)
      3) BALANCO_ELETRICO_NE (CODSUBS 3)
    """
    df_recalc = df_base_com_corte.copy()
    df_recalc["CODSUBS"] = pd.to_numeric(df_recalc["CODSUBS"], errors="coerce").astype("Int64")

    cols_num = [
        "VALOR_CARGA",
        "EOL_MAX",
        "MMGD_MAX",
        "PCH_MAX",
        "PCT_MAX",
        "UFV_MAX",
        "UHE_MIN",
        "UTE_MIN",
        "LIMITE_NNE",
        "LIMITE_NE",
        "EOL_CORTADO",
        "UFV_CORTADO",
    ]
    for col in cols_num:
        if col in df_recalc.columns:
            df_recalc[col] = pd.to_numeric(df_recalc[col], errors="coerce").fillna(0.0)

    # 1) BALANCO_ENERGETICO_SIN (CODSUBS == 99)
    mask_sin = df_recalc["CODSUBS"] == 99
    df_recalc.loc[mask_sin, "BALANCO_ENERGETICO_SIN"] = (
        df_recalc.loc[mask_sin, "VALOR_CARGA"]
        - df_recalc.loc[mask_sin, "EOL_CORTADO"]
        - df_recalc.loc[mask_sin, "MMGD_MAX"]
        - df_recalc.loc[mask_sin, "PCH_MAX"]
        - df_recalc.loc[mask_sin, "PCT_MAX"]
        - df_recalc.loc[mask_sin, "UFV_CORTADO"]
        - df_recalc.loc[mask_sin, "UHE_MIN"]
        - df_recalc.loc[mask_sin, "UTE_MIN"]
    )

    # 2) BALANCO_ELETRICO_NNE (CODSUBS == 34)
    mask_34 = df_recalc["CODSUBS"] == 34
    df_recalc.loc[mask_34, "BALANCO_ELETRICO_NNE"] = (
        df_recalc.loc[mask_34, "VALOR_CARGA"]
        + df_recalc.loc[mask_34, "LIMITE_NNE"]
        - df_recalc.loc[mask_34, "EOL_CORTADO"]
        - df_recalc.loc[mask_34, "MMGD_MAX"]
        - df_recalc.loc[mask_34, "PCH_MAX"]
        - df_recalc.loc[mask_34, "PCT_MAX"]
        - df_recalc.loc[mask_34, "UFV_CORTADO"]
        - df_recalc.loc[mask_34, "UHE_MIN"]
        - df_recalc.loc[mask_34, "UTE_MIN"]
    )

    # 3) BALANCO_ELETRICO_NE (CODSUBS == 3)
    mask_3 = df_recalc["CODSUBS"] == 3
    df_recalc.loc[mask_3, "BALANCO_ELETRICO_NE"] = (
        df_recalc.loc[mask_3, "VALOR_CARGA"]
        + df_recalc.loc[mask_3, "LIMITE_NE"]
        - df_recalc.loc[mask_3, "EOL_CORTADO"]
        - df_recalc.loc[mask_3, "MMGD_MAX"]
        - df_recalc.loc[mask_3, "PCH_MAX"]
        - df_recalc.loc[mask_3, "PCT_MAX"]
        - df_recalc.loc[mask_3, "UFV_CORTADO"]
        - df_recalc.loc[mask_3, "UHE_MIN"]
        - df_recalc.loc[mask_3, "UTE_MIN"]
    )

    return df_recalc


def _distribui_despachavel_em_cascata(
    df: pd.DataFrame,
    fonte: str,
    max_col: str,
    min_col: str,
    incluir_deficit: bool = False,
) -> pd.DataFrame:
    """Distribui UHE/UTE adicional respeitando NE e, depois, NNE.

    A geração é iniciada proporcionalmente à disponibilidade. Primeiro limita
    o acréscimo do NE (CODSUBS 3), realocando-o para o Norte (4); em seguida
    limita o fluxo N+NE (34), deslocando o excedente para SE+S (12). Os casos
    raros de capacidade insuficiente para a realocação reduzem a geração total
    e aparecem como déficit na etapa térmica.
    """
    keys = ["CASO", "DATA", "ANO", "MES", "HORA", "CENARIO", "PERFIL_CARGA"]
    out = df.copy()
    out["CODSUBS"] = pd.to_numeric(out["CODSUBS"], errors="coerce").astype("Int64")
    selected = out["CODSUBS"].isin([3, 4, 12, 34, 99])
    bloco = out.loc[selected].copy()
    outros = out.loc[~selected].copy()

    balance_cols = ["BALANCO_ENERGETICO_SIN", "BALANCO_ELETRICO_NNE", "BALANCO_ELETRICO_NE"]
    for col in [max_col, min_col, "VALOR_CARGA"] + balance_cols:
        if col not in bloco.columns:
            bloco[col] = 0.0
        bloco[col] = pd.to_numeric(bloco[col], errors="coerce").fillna(0.0)
        if col in balance_cols:
            # As atualizações abaixo têm precisão float64; evita atribuição
            # com perda implícita em colunas carregadas como float32.
            bloco[col] = bloco[col].astype(float)

    disp_col = f"{fonte}_DISP"
    bloco[disp_col] = (bloco[max_col] - bloco[min_col]).clip(lower=0.0)
    wide_cols = [disp_col, min_col, "VALOR_CARGA"] + balance_cols
    wide = bloco[keys + ["CODSUBS"] + wide_cols].pivot_table(
        index=keys, columns="CODSUBS", values=wide_cols, aggfunc="first", observed=True
    )

    def get(col: str, cod: int) -> pd.Series:
        if (col, cod) in wide.columns:
            return wide[(col, cod)].fillna(0.0).astype(float)
        return pd.Series(0.0, index=wide.index, dtype=float)

    disp12, disp3, disp4, disp99 = (get(disp_col, c) for c in [12, 3, 4, 99])
    min12, min3, min4, min34, min99 = (get(min_col, c) for c in [12, 3, 4, 34, 99])
    bal99 = get("BALANCO_ENERGETICO_SIN", 99)
    bal_nne = get("BALANCO_ELETRICO_NNE", 34)
    bal_ne = get("BALANCO_ELETRICO_NE", 3)

    geracao_sin = np.minimum(disp99, bal99.clip(lower=0.0))
    fator = geracao_sin.div(disp99.replace(0.0, np.nan)).fillna(0.0)
    g12, g3, g4 = disp12 * fator, disp3 * fator, disp4 * fator

    # Primeiro limite: exportação do NE.
    permitido_ne = bal_ne.clip(lower=0.0)
    reducao_ne = (g3 - permitido_ne).clip(lower=0.0)
    g3 = np.minimum(g3, permitido_ne)
    desloca_ne_n = np.minimum(reducao_ne, (disp4 - g4).clip(lower=0.0))
    g4 = g4 + desloca_ne_n
    restante_ne = reducao_ne - desloca_ne_n
    g12 = g12 + np.minimum(restante_ne, (disp12 - g12).clip(lower=0.0))

    # Segundo limite: exportação conjunta N+NE. A redução sai primeiro do N;
    # se necessário, reduz também o NE para nunca produzir valor negativo.
    permitido_nne = bal_nne.clip(lower=0.0)
    reducao_nne = (g3 + g4 - permitido_nne).clip(lower=0.0)
    reduz_n = np.minimum(reducao_nne, g4)
    g4 = g4 - reduz_n
    reduz_ne_por_nne = np.minimum(reducao_nne - reduz_n, g3)
    g3 = g3 - reduz_ne_por_nne
    liberado_nne = reduz_n + reduz_ne_por_nne
    g12 = g12 + np.minimum(liberado_nne, (disp12 - g12).clip(lower=0.0))

    g34 = g3 + g4
    g99 = g12 + g34
    bal_ne_new = bal_ne - g3
    bal_nne_new = bal_nne - g34
    bal99_new = bal99 - g99

    finals = {
        12: g12 + min12,
        3: g3 + min3,
        4: g4 + min4,
        34: g34 + min34,
        99: g99 + min99,
    }
    records = []
    for cod, geracao in finals.items():
        item = pd.DataFrame({fonte: geracao, "CODSUBS": cod}, index=wide.index).reset_index()
        item[disp_col] = get(disp_col, cod).to_numpy()
        if cod == 3:
            item["__BAL_NE"] = bal_ne_new.to_numpy()
            item[f"reducao_{fonte}_NE"] = reducao_ne.to_numpy()
        if cod == 34:
            item["__BAL_NNE"] = bal_nne_new.to_numpy()
            item[f"reducao_{fonte}_NNE"] = reducao_nne.to_numpy()
        if cod == 99:
            item["__BAL_SIN"] = bal99_new.to_numpy()
            if incluir_deficit:
                item["DEFICIT"] = bal99_new.clip(lower=0.0).to_numpy()
        records.append(item)

    if incluir_deficit:
        # Rateio do déficit entre SE+S, NE e N pela carga; depois o 12 será
        # distribuído a SE/CO e Sul na função de realocação final.
        carga12, carga3, carga4 = (get("VALOR_CARGA", c) for c in [12, 3, 4])
        carga_total = carga12 + carga3 + carga4
        deficit_total = bal99_new.clip(lower=0.0)
        for record in records:
            cod = int(record["CODSUBS"].iloc[0])
            if cod not in [12, 3, 4, 34]:
                continue
            if cod == 12:
                parte = deficit_total * np.where(carga_total > 0, carga12 / carga_total, 1 / 3)
            elif cod == 3:
                parte = deficit_total * np.where(carga_total > 0, carga3 / carga_total, 1 / 3)
            elif cod == 4:
                parte = deficit_total * np.where(carga_total > 0, carga4 / carga_total, 1 / 3)
            else:
                parte3 = deficit_total * np.where(carga_total > 0, carga3 / carga_total, 1 / 3)
                parte4 = deficit_total * np.where(carga_total > 0, carga4 / carga_total, 1 / 3)
                parte = parte3 + parte4
            record["DEFICIT"] = np.asarray(parte)

    updates = pd.concat(records, ignore_index=True)
    bloco = bloco.merge(updates, on=keys + ["CODSUBS"], how="left", suffixes=("", "_novo"), validate="one_to_one")
    for col in [fonte, disp_col, f"reducao_{fonte}_NE", f"reducao_{fonte}_NNE", "DEFICIT"]:
        novo = f"{col}_novo"
        if novo in bloco.columns:
            bloco[col] = bloco[novo].where(bloco[novo].notna(), bloco.get(col, np.nan))
            bloco = bloco.drop(columns=[novo])
        # Quando a coluna não existia no dataframe de entrada, o merge já a
        # inseriu diretamente com o nome final (sem sufixo) e nada mais é
        # necessário.
    if "__BAL_NE" in bloco.columns:
        bloco.loc[bloco["CODSUBS"].eq(3), "BALANCO_ELETRICO_NE"] = bloco.loc[bloco["CODSUBS"].eq(3), "__BAL_NE"]
    if "__BAL_NNE" in bloco.columns:
        bloco.loc[bloco["CODSUBS"].eq(34), "BALANCO_ELETRICO_NNE"] = bloco.loc[bloco["CODSUBS"].eq(34), "__BAL_NNE"]
    if "__BAL_SIN" in bloco.columns:
        bloco.loc[bloco["CODSUBS"].eq(99), "BALANCO_ENERGETICO_SIN"] = bloco.loc[bloco["CODSUBS"].eq(99), "__BAL_SIN"]
    bloco = bloco.drop(columns=["__BAL_NE", "__BAL_NNE", "__BAL_SIN"], errors="ignore")
    return pd.concat([outros, bloco], ignore_index=True)


def distribui_UHE(df_balanco_recalculado_com_corte: pd.DataFrame) -> pd.DataFrame:
    """Completa a demanda com geração hidráulica, em cascata NE → NNE."""
    return _distribui_despachavel_em_cascata(
        df_balanco_recalculado_com_corte, "GH", "UHE_MAX", "UHE_MIN"
    )


def distribui_UTE(df_uhe: pd.DataFrame) -> pd.DataFrame:
    """Completa a demanda com geração térmica, em cascata NE → NNE."""
    return _distribui_despachavel_em_cascata(
        df_uhe, "GT", "UTE_MAX", "UTE_MIN", incluir_deficit=True
    )


def gera_base_com_corte(df_ute: pd.DataFrame, carga: pd.DataFrame) -> pd.DataFrame:
    """
    Base final (parte 1) + junções:
      1) MMGD         = MMGD_MAX
      (1.5) CORTE DIST     = corte adicional necessário no SIN após esgotar
            EOL/UFV; não é aplicado a fontes não modeladas
      2) EOL          = EOL_CORTADO
      3) UFV          = UFV_CORTADO
      4) EOL_CORTE    = EOL_MAX - EOL
      5) UFV_CORTE    = UFV_MAX - UFV
      6) PCH          = PCH_MAX
      7) PCT          = PCT_MAX
      8) Renomear GH  -> UHE
      9) Renomear GT  -> UTE
     10) Remove auxiliares de cálculo, preservando os balanços diagnósticos
     11) Renomear colunas de “corte”
     12) Drop extra: 'EOL_MAX+UFV_MAX', 'GH_DISP', 'GT_DISP', 'EOL_CORTADO', 'UFV_CORTADO'
     13) Renomear: EOL_CORTE -> CORTE EOL ; UFV_CORTE -> CORTE UFV
     14) Join **carga** → PATAMAR  (por CASO, ANO, MES, HORA, PERFIL_CARGA)
     15) Join carga   → OCORRENCIA PERFIL CARGA (por CASO, ANO, MES, HORA, PERFIL_CARGA)
    """
    df = df_ute

    # Garantias de existência/numérico
    base_num_cols = [
        "MMGD_MAX", "EOL_MAX", "UFV_MAX", "PCH_MAX", "PCT_MAX",
        "EOL_CORTADO", "UFV_CORTADO", "VALOR_CARGA"
    ]
    for col in base_num_cols:
        if col not in df.columns:
            df[col] = 0.0
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    # 8) Renomear GH -> UHE
    if "GH" in df.columns:
        df = df.rename(columns={"GH": "UHE"})
    else:
        df["UHE"] = pd.to_numeric(df.get("UHE", 0.0), errors="coerce").fillna(0.0)

    # 9) Renomear GT -> UTE
    if "GT" in df.columns:
        df = df.rename(columns={"GT": "UTE"})
    else:
        df["UTE"] = pd.to_numeric(df.get("UTE", 0.0), errors="coerce").fillna(0.0)

    # 1) MMGD
    df["MMGD"] = df["MMGD_MAX"]

    # (1.5) Um plano válido já chega limitado ao potencial físico. Se este
    # invariante for quebrado, falha cedo para não mascarar um balanço inválido
    # como ocorria ao zerar uma geração negativa neste ponto.
    tol = 1e-7
    # O limite físico é aplicado nas quatro linhas físicas. Os agregados são
    # reconstruídos a partir delas e podem carregar arredondamento float32 da
    # entrada, portanto não são usados para rejeitar um plano válido.
    mask_fisico = pd.to_numeric(df["CODSUBS"], errors="coerce").isin([1, 2, 3, 4])
    eol_min_lim = pd.to_numeric(df.get("EOL_MIN", 0.0), errors="coerce").fillna(0.0).astype(float)
    ufv_min_lim = pd.to_numeric(df.get("UFV_MIN", 0.0), errors="coerce").fillna(0.0).astype(float)
    eol_max_lim = pd.to_numeric(df.get("EOL_MAX", 0.0), errors="coerce").fillna(0.0).astype(float)
    ufv_max_lim = pd.to_numeric(df.get("UFV_MAX", 0.0), errors="coerce").fillna(0.0).astype(float)

    eol_min_lim = np.clip(eol_min_lim, 0.0, eol_max_lim)
    ufv_min_lim = np.clip(ufv_min_lim, 0.0, ufv_max_lim)

    invalido = mask_fisico & (
        (df["EOL_CORTADO"] < eol_min_lim - tol)
        | (df["UFV_CORTADO"] < ufv_min_lim - tol)
        | (df["EOL_CORTADO"] > eol_max_lim + tol)
        | (df["UFV_CORTADO"] > ufv_max_lim + tol)
    )
    if invalido.any():
        raise ValueError("Plano de corte fora do potencial físico de EOL/UFV")

    df["EOL_CORTADO"] = df["EOL_CORTADO"].clip(lower=eol_min_lim, upper=eol_max_lim)
    df["UFV_CORTADO"] = df["UFV_CORTADO"].clip(lower=ufv_min_lim, upper=ufv_max_lim)

    # Preserva o CORTE DIST apurado por subsistema na etapa de aplicação do corte
    if "CORTE DIST" not in df.columns:
        df["CORTE DIST"] = 0.0
    else:
        df["CORTE DIST"] = pd.to_numeric(df["CORTE DIST"], errors="coerce").fillna(0.0)

    # 2) EOL / 3) UFV
    df["EOL"] = df["EOL_CORTADO"]
    df["UFV"] = df["UFV_CORTADO"]

    # 6) PCH / 7) PCT
    df["PCH"] = df["PCH_MAX"]
    df["PCT"] = df["PCT_MAX"]

    # 4) / 5) cortes imediatos
    df["EOL_CORTE"] = df["EOL_MAX"] - df["EOL"]
    df["UFV_CORTE"] = df["UFV_MAX"] - df["UFV"]

    # Diagnósticos físicos após o despacho: CORTE DIST representa o corte
    # adicional necessário no subsistema e no SIN após esgotar o potencial de EOL/UFV.
    for col in ["BALANCO_ENERGETICO_SIN", "BALANCO_ELETRICO_NNE", "BALANCO_ELETRICO_NE"]:
        if col not in df.columns:
            df[col] = 0.0
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    cod = pd.to_numeric(df["CODSUBS"], errors="coerce")

    # No SIN, assegura conciliação exata com o balanço energético final se este exceder a soma
    sobra_sin_balanco = (-df.loc[cod.eq(99), "BALANCO_ENERGETICO_SIN"]).clip(lower=0.0)
    if sobra_sin_balanco.notna().any():
        df.loc[cod.eq(99), "CORTE DIST"] = np.maximum(df.loc[cod.eq(99), "CORTE DIST"], sobra_sin_balanco)

    # Resíduos de ponto flutuante são arredondados a centésimos na saída. Sem
    # esta tolerância, um erro de 0,01 MW aparece como corte físico no painel.
    df.loc[df["CORTE DIST"].le(0.01), "CORTE DIST"] = 0.0
    df["VIOLACAO_LIMITE_NE"] = 0.0
    df.loc[cod.eq(3), "VIOLACAO_LIMITE_NE"] = (
        -df.loc[cod.eq(3), "BALANCO_ELETRICO_NE"]
    ).clip(lower=0.0)
    df["VIOLACAO_LIMITE_NNE"] = 0.0
    keys_balanco = ["CASO", "DATA", "ANO", "MES", "HORA", "CENARIO", "PERFIL_CARGA"]
    violacao_nne = (
        df.loc[cod.eq(34), keys_balanco + ["BALANCO_ELETRICO_NNE"]]
        .drop_duplicates(keys_balanco)
        .rename(columns={"BALANCO_ELETRICO_NNE": "__BALANCO_NNE_FINAL"})
    )
    df = df.merge(violacao_nne, on=keys_balanco, how="left", validate="many_to_one")
    residual_nne = (-pd.to_numeric(df["__BALANCO_NNE_FINAL"], errors="coerce").fillna(0.0)).clip(lower=0.0)
    # O agregado 34 é mantido internamente; a cópia no SIN garante que o
    # diagnóstico esteja disponível nos cinco arquivos públicos de saída.
    cod_final = pd.to_numeric(df["CODSUBS"], errors="coerce")
    mask_nne_diag = cod_final.isin([34, 99])
    df.loc[mask_nne_diag, "VIOLACAO_LIMITE_NNE"] = residual_nne[mask_nne_diag]
    df = df.drop(columns=["__BALANCO_NNE_FINAL"])

    # 10) Remove apenas auxiliares; os três balanços são mantidos no output
    # para permitir conferir as duas restrições de exportação.
    df = df.drop(columns=[c for c in [
        "CORTE_ENERGETICO_AGRUP_SUBS",
        "reducao_GH", "reducao_GT",
        "reducao_GH_NE", "reducao_GH_NNE",
        "reducao_GT_NE", "reducao_GT_NNE",
    ] if c in df.columns], errors="ignore")

    # 11) Renomear colunas de corte
    df = df.rename(columns={
        "corte_en":        "CORTE ENERGETICO",
        "corte_conf":      "CORTE CONFIABILIDADE",
        "corte_SSE":       "CORTE SE+S",
        "corte_NNE":       "CORTE NE+N",
        "corte_NE":        "CORTE NE",
        "corte_NSSE":      "CORTE N+S+SE",
        "corte_NNE_conf":  "CORTE CONFIABILIDADE NE+N",
        "corte_NNE_en":    "CORTE ENERGETICO NE+N",
        "corte_total":     "CORTE TOTAL",
    })



    # 12) Drop extra
    df = df.drop(columns=[c for c in ["EOL_MAX+UFV_MAX", "GH_DISP", "GT_DISP", "EOL_CORTADO", "UFV_CORTADO"]
                          if c in df.columns], errors="ignore")

    # 13) Renomear cortes finais
    df = df.rename(columns={"EOL_CORTE": "CORTE EOL", "UFV_CORTE": "CORTE UFV"})

    # 14 + 15) Trazer PATAMAR e OCORRENCIA PERFIL CARGA da 'carga' por
    #          CASO, ANO, MES, HORA, PERFIL_CARGA (PERFIL na 'carga')
    req_carga = ["CASO","ANO","MES","HORA","PERFIL","PATAMAR","OCORRENCIA_CENARIO"]
    missing = [c for c in req_carga if c not in carga.columns]
    if missing:
        raise KeyError(f"Colunas ausentes em 'carga': {missing}")

    car = (
        carga[req_carga]
        .rename(columns={"PERFIL": "PERFIL_CARGA"})
        .drop_duplicates(subset=["CASO","ANO","MES","HORA","PERFIL_CARGA"], keep="first")
    )

    df = df.merge(
        car[["CASO","ANO","MES","HORA","PERFIL_CARGA","PATAMAR","OCORRENCIA_CENARIO"]],
        on=["CASO","ANO","MES","HORA","PERFIL_CARGA"],
        how="left"
    )

    # Renomear OCORRENCIA_CENARIO -> OCORRENCIA PERFIL CARGA
    if "OCORRENCIA_CENARIO" in df.columns:
        df = df.rename(columns={"OCORRENCIA_CENARIO": "OCORRENCIA PERFIL CARGA"})

    return df

def _realoca_par_vetorizado(df: pd.DataFrame, keys: list[str],
                            parent_cod: int, children: tuple[int, int],
                            val_col: str, max_col: str, min_col: str,
                            alert_col: str) -> pd.DataFrame:
    """
    Realoca (vetorizado) o 'val_col' dos filhos `children` para bater o total do pai `parent_cod`,
    proporcional a `max_col`, respeitando piso `min_col` e teto `max_col`.
    Se o total do pai exceder os tetos combinados, os filhos ficam travados no MAX.
    (Par: children=(1,2) ou (3,4))
    """
    out = df

    # 1) total do pai por chave
    pai = (out[out["CODSUBS"] == parent_cod][keys + [val_col]]
           .drop_duplicates(keys))
    pai = pai.rename(columns={val_col: f"__total_{val_col}_{parent_cod}"})

    # 2) filhos do par
    cA, cB = children
    is_child = out["CODSUBS"].isin(children)

    # Se não há linhas filhas, nada a realocar
    if not is_child.any():
        return out

    filhos = out.loc[is_child, keys + ["CODSUBS", val_col, max_col, min_col]].copy()

    # 3) traz total do pai
    filhos = filhos.merge(pai, on=keys, how="left")
    tot_col = f"__total_{val_col}_{parent_cod}"
    for col in [tot_col, val_col, max_col, min_col]:
        filhos[col] = pd.to_numeric(filhos.get(col, 0.0), errors="coerce").fillna(0.0)

    # 4) agregados do par
    grp = filhos.groupby(keys, dropna=False, observed=True)
    sum_floors  = grp[min_col].transform("sum")
    sum_weights = grp[max_col].transform("sum")
    child_cnt   = grp["CODSUBS"].transform("count")

    total_pai = filhos[tot_col]
    rem       = total_pai - sum_floors  # acima do piso

    # 5) alocação base (piso + extra proporcional ao MAX; se pesos==0 divide igual)
    proporcao_base = np.where(sum_weights > 0,
                              filhos[max_col] / sum_weights,
                              1.0 / np.maximum(child_cnt, 1))
    extra = np.where(rem > 0, rem * proporcao_base, 0.0)
    filhos["__aloc"] = filhos[min_col] + extra

    # 6) trata teto no par indo para "wide"
    wide = filhos.pivot_table(index=keys, columns="CODSUBS",
                              values=["__aloc", max_col, min_col], aggfunc="first", observed=True)

    # Se o pivot ficou vazio ou não gerou __aloc, retorna sem alteração
    if wide.empty or "__aloc" not in wide.columns.get_level_values(0):
        out = out.drop(columns=[f"__total_{val_col}_{parent_cod}"], errors="ignore")
        return out

    def _w(block, cod):
        col = (block, cod)
        return wide[col].fillna(0.0) if col in wide.columns else pd.Series(0.0, index=wide.index)

    a     = _w("__aloc", cA)
    b     = _w("__aloc", cB)
    max_a = _w(max_col,  cA)
    max_b = _w(max_col,  cB)

    over_a = np.maximum(a - max_a, 0.0)
    over_b = np.maximum(b - max_b, 0.0)
    head_a = np.maximum(max_a - a, 0.0)
    head_b = np.maximum(max_b - b, 0.0)

    # transfere A->B
    transf_a2b = np.minimum(over_a, head_b)
    a = a - transf_a2b
    b = b + transf_a2b

    # recomputa headrooms
    head_a = np.maximum(max_a - a, 0.0)
    head_b = np.maximum(max_b - b, 0.0)

    # transfere B->A
    over_b = np.maximum(b - max_b, 0.0)
    transf_b2a = np.minimum(over_b, head_a)
    b = b - transf_b2a
    a = a + transf_b2a

    # capa final
    a = np.minimum(a, max_a)
    b = np.minimum(b, max_b)

    # 7) grava de volta no wide
    if ("__aloc", cA) in wide.columns:
        wide[("__aloc", cA)] = a
    if ("__aloc", cB) in wide.columns:
        wide[("__aloc", cB)] = b

    # 8) volta ao "long" SEM sobrescrever val_col antigo (usa __new_val)
    ajust = (
        wide["__aloc"].stack().rename("__new_val").reset_index()
        .rename(columns={"CODSUBS": "CODSUBS"})
    )

    # 9) aplica no dataframe de saída via merge parcial (só nas linhas filhas)
    upd = ajust[keys + ["CODSUBS", "__new_val"]]
    out = out.merge(upd, on=keys + ["CODSUBS"], how="left")

    is_child2 = out["CODSUBS"].isin(children)
    # cria col se não existir
    if val_col not in out.columns:
        out[val_col] = np.nan
    out[val_col] = np.where(is_child2 & out["__new_val"].notna(),
                            out["__new_val"], out[val_col])

    # limpeza
    out = out.drop(columns=[f"__total_{val_col}_{parent_cod}", "__new_val"], errors="ignore")
    return out

def _distribui_total_proporcional(out: pd.DataFrame, keys: list[str],
                                  parent_cod: int, children: tuple[int, int],
                                  total_col: str = "DEFICIT",
                                  peso_col: str = "VALOR_CARGA") -> pd.DataFrame:
    """
    Redistribui o 'total_col' do pai (parent_cod) para os filhos 'children'
    proporcionalmente ao 'peso_col' dos filhos, por grupo de 'keys'.
    - Se a soma dos pesos do par for 0, divide 50/50.
    - Não altera o valor do pai; apenas escreve nos filhos.
    """
    # Modifica in-place (chamador reatribui o retorno)

    # 1) total do pai por chave
    pai = (out[out["CODSUBS"] == parent_cod][keys + [total_col]]
           .drop_duplicates(keys))
    pai = pai.rename(columns={total_col: f"__total_{total_col}_{parent_cod}"})

    # 2) filhos
    m_child = out["CODSUBS"].isin(children)
    filhos = out.loc[m_child, keys + ["CODSUBS", peso_col]].copy()

    # 3) traz total do pai
    filhos = filhos.merge(pai, on=keys, how="left")
    tot_col = f"__total_{total_col}_{parent_cod}"
    filhos[tot_col] = pd.to_numeric(filhos.get(tot_col, 0.0), errors="coerce").fillna(0.0)

    # 4) pesos
    filhos[peso_col] = pd.to_numeric(filhos[peso_col], errors="coerce").fillna(0.0)

    # 5) agregados no par
    grp = filhos.groupby(keys, dropna=False, observed=True)
    sum_pesos  = grp[peso_col].transform("sum")
    child_cnt  = grp["CODSUBS"].transform("count")

    total_pai = filhos[tot_col]

    # 6) proporção (se pesos==0, divide igual)
    proporcao = np.where(sum_pesos > 0,
                         filhos[peso_col] / sum_pesos,
                         1.0 / np.maximum(child_cnt, 1))

    aloc = total_pai * proporcao

    # 7) escreve de volta nos filhos
    # O rateio pode promover para float64; explicita o tipo antes da
    # atribuição para compatibilidade com DataFrames carregados em float32.
    out[total_col] = pd.to_numeric(out.get(total_col, 0.0), errors="coerce").astype(float)
    out.loc[m_child, total_col] = aloc.values

    # limpeza
    out = out.drop(columns=[tot_col], errors="ignore")
    return out

def realoca_geracoes(df: pd.DataFrame) -> pd.DataFrame:
    """
    Realoca, de forma vetorizada, EOL / UFV / UHE / UTE para (1,2) e (3,4) a partir de 12 e 34.
    - Chave: CASO, DATA, ANO, MES, HORA, CENARIO, PERFIL_CARGA
    - Proporcional aos respectivos *_MAX
    - Respeita pisos *_MIN
    - Distribui também o DEFICIT do 12→(1,2) e 34→(3,4) proporcional a VALOR_CARGA
    - Remove colunas ALERTA_* no retorno
    """
    req = [
        "CASO","DATA","ANO","MES","HORA","CENARIO","PERFIL_CARGA","CODSUBS",
        "EOL","UFV","UHE","UTE",
        "EOL_MAX","UFV_MAX","UHE_MAX","UTE_MAX",
        "EOL_MIN","UFV_MIN","UHE_MIN","UTE_MIN",
        "VALOR_CARGA"
    ]
    missing = [c for c in req if c not in df.columns]
    if missing:
        raise KeyError(f"Colunas faltando: {missing}")

    out = df
    keys = ["CASO","DATA","ANO","MES","HORA","CENARIO","PERFIL_CARGA"]

    # garantir numéricos
    num_cols = ["EOL","UFV","UHE","UTE",
                "EOL_MAX","UFV_MAX","UHE_MAX","UTE_MAX",
                "EOL_MIN","UFV_MIN","UHE_MIN","UTE_MIN",
                "VALOR_CARGA"]
    for c in num_cols:
        out[c] = pd.to_numeric(out[c], errors="coerce").fillna(0.0)

    # -------- EOL --------
    out = _realoca_par_vetorizado(
        out, keys, parent_cod=12, children=(1,2),
        val_col="EOL", max_col="EOL_MAX", min_col="EOL_MIN",
        alert_col="ALERTA_EOL_FLOOR_EXCEDE_TOTAL_SSE"
    )
    # Não redistribuir 34→(3,4): o corte no NE já foi aplicado diretamente
    # para respeitar o limite de exportação específico do Nordeste.

    # -------- UFV --------
    out = _realoca_par_vetorizado(
        out, keys, parent_cod=12, children=(1,2),
        val_col="UFV", max_col="UFV_MAX", min_col="UFV_MIN",
        alert_col="ALERTA_UFV_FLOOR_EXCEDE_TOTAL_SSE"
    )

    # -------- UHE --------
    out = _realoca_par_vetorizado(
        out, keys, parent_cod=12, children=(1,2),
        val_col="UHE", max_col="UHE_MAX", min_col="UHE_MIN",
        alert_col="ALERTA_UHE_FLOOR_EXCEDE_TOTAL_SSE"
    )

    # -------- UTE --------
    out = _realoca_par_vetorizado(
        out, keys, parent_cod=12, children=(1,2),
        val_col="UTE", max_col="UTE_MAX", min_col="UTE_MIN",
        alert_col="ALERTA_UTE_FLOOR_EXCEDE_TOTAL_SSE"
    )

    # -------- DEFICIT (novo) --------
    # Se a coluna não existir (edge-case), cria com 0.0
    if "DEFICIT" not in out.columns:
        out["DEFICIT"] = 0.0
    out["DEFICIT"] = pd.to_numeric(out["DEFICIT"], errors="coerce").fillna(0.0)

    # 12 -> (1,2) proporcional a VALOR_CARGA
    out = _distribui_total_proporcional(
        out, keys, parent_cod=12, children=(1,2),
        total_col="DEFICIT", peso_col="VALOR_CARGA"
    )
    # 34→(3,4) também é preservado: o déficit foi calculado diretamente
    # após as restrições em cascata NE→NNE.

    # -------- Remover colunas de ALERTA --------
    alert_cols = [c for c in out.columns if c.startswith("ALERTA_")]
    if alert_cols:
        out = out.drop(columns=alert_cols, errors="ignore")

    return out


def _calcular_ocorrencia_cenario_equiprovavel(df: pd.DataFrame) -> pd.Series:
    """Retorna a probabilidade de cada cenário combinado por caso e mês.

    ``gera_geracao`` forma o produto cartesiano dos cenários de geração
    renovável, simulada e MMGD. Como os arquivos de entrada não fornecem uma
    probabilidade individual, cada combinação observada recebe peso igual. A
    contagem é feita pelos identificadores completos, e não pelo primeiro
    componente numérico do identificador.
    """
    required = ["CASO", "ANO", "MES", "CENARIO"]
    missing = [column for column in required if column not in df.columns]
    if missing:
        raise KeyError(
            "Não foi possível calcular a ocorrência dos cenários; "
            f"colunas ausentes: {', '.join(missing)}"
        )

    scenario = df["CENARIO"].astype("string").str.strip()
    invalid = scenario.isna() | scenario.eq("")
    if invalid.any():
        examples = df.loc[invalid, ["CASO", "ANO", "MES"]].head(3)
        raise ValueError(
            "CENARIO não pode ser vazio para calcular probabilidades. "
            f"Exemplos: {examples.to_dict(orient='records')}"
        )

    group_columns = ["CASO", "ANO", "MES"]
    scenario_count = (
        df.assign(_CENARIO_COMBINADO=scenario)
        .groupby(group_columns, observed=True)["_CENARIO_COMBINADO"]
        .transform("nunique")
    )
    if scenario_count.le(0).any():
        raise ValueError("Não há cenários válidos para calcular probabilidades.")

    return (1.0 / scenario_count).astype(np.float32)


def gera_base_final(
    df_redistribui_para_subsist: pd.DataFrame,
    tabela_pesos: pd.DataFrame | None = None,
    writers=None,
    formato_wide: bool = False,
) -> pd.DataFrame | None:
    """
    Pós-redistribuição: arredonda colunas, garante colunas fixas (inclui
    'OCORRENCIA_PERFIL_CARGA'), cria 'OCORRENCIA_CENARIO', faz MELT em chunks
    e aplica ordenação global estável (CASO -> DATA -> CENARIO -> CODSUBS).

    OTIMIZACAO (Opcao B): se 'writers' (IncrementalParquetWriters) for fornecido,
    cada chunk do melt e escrito DIRETO no Parquet (separado por subsistema),
    sem acumular nem concatenar o resultado long inteiro em memoria. Nesse caso
    retorna None. Reduz drasticamente o pico de RAM por periodo.

    REFATORACAO WIDE (formato_wide=True): grava a base no formato LARGO (1 linha
    por cenario-hora-perfil, variaveis em colunas), SEM o melt. Elimina a
    explosao de ~44x linhas (3M em vez de 133M). O probabilistic consome esse
    formato diretamente (selecionando colunas em vez de filtrar VARIAVEL).
    Requer 'writers'. Retorna None.
    """
    df = df_redistribui_para_subsist

    # 0) Completar faltas com zero nas colunas de corte pedidas
    for c in ["CORTE ENERGETICO", "CORTE CONFIABILIDADE"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)

    # 0.a) Normalizar nomes para underscore (saída final usará PERFIL_CARGA / OCORRENCIA_PERFIL_CARGA)
    rename_norm = {}
    if "PERFIL CARGA" in df.columns:               # veio com espaço? padroniza
        rename_norm["PERFIL CARGA"] = "PERFIL_CARGA"
    if "OCORRENCIA PERFIL CARGA" in df.columns:     # veio com espaço? padroniza
        rename_norm["OCORRENCIA PERFIL CARGA"] = "OCORRENCIA_PERFIL_CARGA"
    if "VALOR_CARGA" in df.columns:                 # mantém CARGA com underscore
        rename_norm["VALOR_CARGA"] = "CARGA"
    df = df.rename(columns=rename_norm)

    # 0.b) Garantir a coluna 'OCORRENCIA_PERFIL_CARGA'
    if "OCORRENCIA_PERFIL_CARGA" not in df.columns:
        df["OCORRENCIA_PERFIL_CARGA"] = np.nan
    else:
        df["OCORRENCIA_PERFIL_CARGA"] = pd.to_numeric(df["OCORRENCIA_PERFIL_CARGA"], errors="coerce").astype(np.float32)

    # 0.c) Criar 'OCORRENCIA_CENARIO' a partir de tabela_pesos ou fallback equiprovável
    if "CENARIO" in df.columns and {"ANO","MES"}.issubset(df.columns):
        if tabela_pesos is not None and not tabela_pesos.empty:
            merge_keys = [c for c in ["CASO", "MES", "CENARIO"] if c in df.columns and c in tabela_pesos.columns]
            if not merge_keys:
                merge_keys = [c for c in ["MES", "CENARIO"] if c in df.columns and c in tabela_pesos.columns]
            df = df.merge(tabela_pesos[merge_keys + ["OCORRENCIA_CENARIO"]], on=merge_keys, how="left")
            if df["OCORRENCIA_CENARIO"].isna().any():
                fallback_vals = _calcular_ocorrencia_cenario_equiprovavel(df)
                df["OCORRENCIA_CENARIO"] = df["OCORRENCIA_CENARIO"].fillna(fallback_vals)
            df["OCORRENCIA_CENARIO"] = df["OCORRENCIA_CENARIO"].astype(np.float32)
        elif "OCORRENCIA_CENARIO" not in df.columns:
            df["OCORRENCIA_CENARIO"] = _calcular_ocorrencia_cenario_equiprovavel(df)

    # 1) Arredondar 2 casas nas colunas numéricas relevantes
    round_cols = [
        "CARGA","EOL_MAX","MMGD_MAX","PCH_MAX","PCT_MAX","UFV_MAX","UHE_MAX","UTE_MAX",
        "EOL_MIN","MMGD_MIN","PCH_MIN","PCT_MIN","UFV_MIN","UHE_MIN","UTE_MIN",
        "LIMITE_NNE","LIMITE_NE",
        "CORTE ENERGETICO","CORTE CONFIABILIDADE","CORTE SE+S","CORTE NE+N",
        "CORTE NE","CORTE N+S+SE","CORTE CONFIABILIDADE NE+N","CORTE ENERGETICO NE+N","CORTE TOTAL",
        "CORTE_CONF_POR_NNE","CORTE_CONF_POR_NE",
        "BALANCO_ENERGETICO_SIN","BALANCO_ELETRICO_NNE","BALANCO_ELETRICO_NE",
        "UHE","UTE","DEFICIT","VIOLACAO_LIMITE_NE","VIOLACAO_LIMITE_NNE",
        "MMGD","CORTE DIST","EOL","UFV","PCH","PCT","CORTE EOL","CORTE UFV"
    ]
    for c in round_cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").round(2)

    # 1.1) *_MIN / *_MAX -> '<BASE> MINIMO' / '<BASE> MAXIMO' (mantém underscore fora desses)
    ren_minmax = {}
    for col in df.columns:
        if col.endswith("_MIN") or col.endswith("_MAX"):
            base, suffix = col.rsplit("_", 1)
            base_fmt = base.replace("_", " ")
            novo = f"{base_fmt} {'MINIMO' if suffix=='MIN' else 'MAXIMO'}"
            ren_minmax[col] = novo
    if ren_minmax:
        df = df.rename(columns=ren_minmax)

    # 2) Tipagem precisa das colunas chave antes do melt
    if "ANO" in df.columns:
        df["ANO"] = pd.to_numeric(df["ANO"], errors="coerce").astype("int16")
    if "MES" in df.columns:
        df["MES"] = pd.to_numeric(df["MES"], errors="coerce").astype("int8")
    if "HORA" in df.columns:
        df["HORA"] = pd.to_numeric(df["HORA"], errors="coerce").astype("int8")
    if "CODSUBS" in df.columns:
        df["CODSUBS"] = pd.to_numeric(df["CODSUBS"], errors="coerce").astype("int8")
    for col in ["LIMITE_NNE", "LIMITE_NE"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("int32")
    if "PATAMAR" in df.columns:
        df["PATAMAR"] = pd.to_numeric(df["PATAMAR"], errors="coerce").astype("int8")

    cat_keys = ["CASO", "DATA", "SUBSISTEMA", "CENARIO", "PERFIL_CARGA", "LIMITE_DETERMINANTE"]
    for c in cat_keys:
        if c in df.columns:
            df[c] = df[c].astype("category")

    # 3) MELT com colunas fixas na ordem pedida, garantindo
    #     PERFIL_CARGA seguido de OCORRENCIA_PERFIL_CARGA
    desired_ids = [
        "CASO","DATA","ANO","MES","HORA","SUBSISTEMA","CODSUBS",
        "CENARIO","OCORRENCIA_CENARIO","PERFIL_CARGA","OCORRENCIA_PERFIL_CARGA",
        "LIMITE_NNE","LIMITE_NE","LIMITE_DETERMINANTE","PATAMAR"
    ]
    id_vars = [c for c in desired_ids if c in df.columns]

    # OTIMIZACAO (Opcao A): nao materializar no melt variaveis que o pipeline
    # probabilistico NUNCA consome. Essas colunas sao agregados intermediarios
    # (cortes por fronteira NE/NNE e colunas auxiliares) usados so durante o
    # calculo; gera-las no formato longo (x N linhas) e desperdicio de tempo,
    # memoria e disco. Removê-las reduz ~20% do volume do resultado final.
    _MELT_EXCLUIR = {
        "CORTE SE+S", "CORTE NE+N", "CORTE NE", "CORTE N+S+SE",
        "CORTE CONFIABILIDADE NE+N", "CORTE ENERGETICO NE+N",
        "corte_NE_conf", "corte_NE_en", "OCORRENCIA PERFIL CARGA",
    }
    value_vars = [c for c in df.columns if c not in id_vars and c not in _MELT_EXCLUIR]

    # ===================================================================
    # MODO WIDE (refatoracao): grava a base LARGA sem melt e retorna.
    # Mantem id_vars + value_vars (variaveis em colunas). O probabilistic
    # consome este formato selecionando colunas. Evita a explosao de ~44x.
    # ===================================================================
    if formato_wide:
        if writers is None:
            raise ValueError("formato_wide=True requer writers (escrita por subsistema).")
        cols_out = [c for c in (id_vars + value_vars) if c in df.columns]
        df_wide = df[cols_out]
        # ordena pela chave canonica (sobre as 3M linhas - barato)
        gsort = [c for c in ["CASO","DATA","CENARIO","CODSUBS"] if c in df_wide.columns]
        if gsort:
            df_wide = df_wide.sort_values(gsort, kind="mergesort", ignore_index=True)
        if "SUBSISTEMA" in df_wide.columns:
            for subsistema, grupo in df_wide.groupby("SUBSISTEMA", observed=True):
                writers.write(grupo, str(subsistema))
                del grupo
        del df, df_wide
        gc.collect()
        return None

    # OTIMIZACAO: ordena o DataFrame WIDE (ex: 3M linhas) ANTES do melt, em vez de
    # ordenar o resultado LONG (ex: 133M linhas) depois. O melt preserva a ordem das
    # linhas-id, entao o long sai ja ordenado pela mesma chave, com ~44x menos dados
    # para ordenar. Conteudo identico ao sort pos-melt.
    global_sort = [c for c in ["CASO","DATA","CENARIO","CODSUBS"] if c in df.columns]
    if global_sort:
        df = df.sort_values(global_sort, kind="mergesort", ignore_index=True)

    out_chunks: list[pd.DataFrame] = []
    chunk_keys = [k for k in ["CASO","ANO","MES"] if k in df.columns]

    if not value_vars or df.empty:
        # Nada para fazer melt — retorna DataFrame vazio com estrutura esperada
        final = pd.DataFrame(columns=id_vars + ["VARIAVEL", "VALOR"])
        if writers is not None:
            return None
        return final

    final_order_cols = [c for c in desired_ids if c in df.columns] + ["VARIAVEL", "VALOR"]

    def _melt_chunk(chunk: pd.DataFrame) -> pd.DataFrame:
        dl = chunk.melt(
            id_vars=id_vars, value_vars=value_vars,
            var_name="VARIAVEL", value_name="VALOR"
        )
        if "VALOR" in dl.columns:
            dl["VALOR"] = pd.to_numeric(dl["VALOR"], errors="coerce").astype(np.float32)
        dl["VARIAVEL"] = dl["VARIAVEL"].astype("category")
        return dl

    def _escrever_streaming(dl: pd.DataFrame) -> None:
        # ordem de colunas final e separacao por subsistema (ignora agregados)
        cols = [c for c in final_order_cols if c in dl.columns]
        dl = dl[cols]
        if "SUBSISTEMA" not in dl.columns:
            return
        for subsistema, grupo in dl.groupby("SUBSISTEMA", observed=True):
            writers.write(grupo, str(subsistema))
            del grupo

    # Monta a lista de chunks (por CASO/ANO/MES) ou um unico bloco
    if not chunk_keys:
        iteravel = [df]
    else:
        iteravel = (chunk for _, chunk in df.groupby(chunk_keys, sort=False, dropna=False, observed=True))

    if writers is not None:
        # STREAMING: melta cada chunk e escreve direto, sem acumular em RAM
        for chunk in iteravel:
            dl = _melt_chunk(chunk)
            _escrever_streaming(dl)
            del dl, chunk
            gc.collect()
        del df; gc.collect()
        return None

    # Modo em memoria (writers=None): acumula e concatena (comportamento original)
    for chunk in iteravel:
        out_chunks.append(_melt_chunk(chunk))
        del chunk
        gc.collect()

    del df; gc.collect()  # libera o wide antes do concat

    if not out_chunks:
        final = pd.DataFrame(columns=id_vars + ["VARIAVEL", "VALOR"])
    elif len(out_chunks) > 1:
        final = pd.concat(out_chunks, ignore_index=True, copy=False)
    else:
        final = out_chunks[0]
    del out_chunks; gc.collect()

    # 4) Ordenacao ja aplicada ANTES do melt (no df wide). Nao reordenar aqui o long.

    # ordem de colunas final (garante PERFIL_CARGA seguido de OCORRENCIA_PERFIL_CARGA)
    final_order = [c for c in desired_ids if c in final.columns] + ["VARIAVEL","VALOR"]
    final = final[final_order]

    return final


# ===========================================================================
# Infraestrutura de processamento por período (Tasks 1, 2, 3)
# ===========================================================================

class IncrementalParquetWriters:
    """
    Gerencia múltiplos ParquetWriters, um por subsistema.
    Permite escrita incremental mantendo arquivo único por subsistema.
    """

    def __init__(self, output_dir: Path, prefixo: str = "curtailment"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.prefixo = prefixo
        self.writers: dict[str, pq.ParquetWriter] = {}
        self.schemas: dict[str, pa.Schema] = {}

    @staticmethod
    def _nome_padrao(valor: object) -> str:
        texto = "SEM_SUBSISTEMA" if pd.isna(valor) else str(valor).strip()
        if texto.upper() == "SE/CO":
            return "SUDESTE"
        texto = unicodedata.normalize("NFKD", texto)
        texto = texto.encode("ascii", "ignore").decode("ascii")
        texto = re.sub(r"[^A-Za-z0-9_-]+", "_", texto).strip("_")
        return texto or "SEM_SUBSISTEMA"

    def write(self, df: pd.DataFrame, subsistema: str) -> None:
        """
        Escreve um batch de dados para o subsistema especificado.
        Cria o writer na primeira chamada, reutiliza nas seguintes.
        """
        # Ignora subsistemas agregados
        if subsistema in {"NE+N", "SE+S", "NE_N", "SE_S"}:
            return

        sufixo = self._nome_padrao(subsistema)
        if sufixo in {"NE_N", "SE_S"}:
            return

        table = pa.Table.from_pandas(df, preserve_index=False)

        if sufixo not in self.writers:
            filepath = self.output_dir / f"{self.prefixo}_{sufixo}.parquet"
            self.schemas[sufixo] = table.schema
            self.writers[sufixo] = pq.ParquetWriter(
                str(filepath),
                schema=table.schema,
                compression="gzip",
                flavor="spark",
                coerce_timestamps="ms",
                allow_truncated_timestamps=True,
            )

        self.writers[sufixo].write_table(table)

    def close_all(self) -> None:
        """Fecha todos os writers, finalizando os arquivos."""
        for writer in self.writers.values():
            writer.close()
        self.writers.clear()


def get_unique_periods(carga: pd.DataFrame, gerns: pd.DataFrame,
                       gersim: pd.DataFrame, mmgd: pd.DataFrame) -> list[tuple[int, int]]:
    """
    Extrai os pares únicos (ANO, MES) presentes em todos os DataFrames de entrada.
    Retorna lista ordenada de tuplas [(ano, mes), ...].
    """
    all_periods: set[tuple[int, int]] = set()
    for df in [carga, gerns, gersim, mmgd]:
        if {"ANO", "MES"}.issubset(df.columns):
            pairs = df[["ANO", "MES"]].drop_duplicates()
            all_periods.update(
                zip(pairs["ANO"].astype(int), pairs["MES"].astype(int))
            )
    return sorted(all_periods)


def filter_by_period(df: pd.DataFrame, ano: int, mes: int) -> pd.DataFrame:
    """
    Filtra um DataFrame para um período específico (ANO, MES).
    Retorna o subset filtrado sem copiar dados desnecessariamente.
    """
    mask = (df["ANO"] == ano) & (df["MES"] == mes)
    return df.loc[mask].copy()


def clear_output_directory() -> None:
    """Remove todos os arquivos e subpastas da pasta output, exceto .gitkeep."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for item in OUTPUT_DIR.iterdir():
        if item.name == ".gitkeep":
            continue
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()


# ===========================================================================
# Histórico de execuções (backup ao limpar resultados)
# ===========================================================================

def _tem_resultado_output() -> bool:
    """True se há um resultado de curtailment na pasta output."""
    return (OUTPUT_DIR / "curtailment_SIN.parquet").exists()


def _descobrir_caso() -> str:
    """Tenta descobrir o CASO do resultado atual (para rotular o backup)."""
    import json
    p = OUTPUT_DIR / "curtailment_SIN.parquet"
    if not p.exists():
        return ""
    try:
        df = pd.read_parquet(p, columns=["CASO"]).head(1)
        if not df.empty:
            return str(df["CASO"].iloc[0])
    except Exception:
        pass
    return ""


def arquivar_output(execution_time: str = "") -> str | None:
    """
    MOVE o conteúdo atual de output/ para output_history/<timestamp>_<caso>/,
    criando um backup da execução. Grava _meta.json com data, caso e tempo.
    Mantém apenas os últimos MAX_HISTORICO backups (remove os mais antigos).
    Retorna o nome da pasta de backup criada, ou None se não havia resultado.
    """
    import json
    from datetime import datetime

    if not _tem_resultado_output():
        return None

    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    caso = _descobrir_caso()
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    nome = f"{ts}__{caso}" if caso else ts
    destino = HISTORY_DIR / nome
    # garante nome único
    _i = 1
    while destino.exists():
        destino = HISTORY_DIR / f"{nome}_{_i}"
        _i += 1
    destino.mkdir(parents=True, exist_ok=True)

    # move todos os itens do output (exceto .gitkeep) para o backup
    n_arquivos = 0
    for item in OUTPUT_DIR.iterdir():
        if item.name == ".gitkeep":
            continue
        shutil.move(str(item), str(destino / item.name))
    n_arquivos = sum(1 for _ in destino.rglob("*.parquet"))

    # metadados do backup
    meta = {
        "data": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "caso": caso,
        "tempo_execucao": execution_time,
        "n_arquivos": n_arquivos,
        "pasta": destino.name,
    }
    try:
        with open(destino / "_meta.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

    _limpar_historico_antigo()
    return destino.name


def _limpar_historico_antigo() -> None:
    """Mantém apenas os MAX_HISTORICO backups mais recentes."""
    if not HISTORY_DIR.exists():
        return
    backups = sorted(
        [d for d in HISTORY_DIR.iterdir() if d.is_dir()],
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    for antigo in backups[MAX_HISTORICO:]:
        shutil.rmtree(antigo, ignore_errors=True)


def listar_historico() -> list[dict]:
    """
    Lista os backups de execução (mais recente primeiro).
    Retorna lista de dicts com: pasta, data, caso, tempo_execucao, n_arquivos.
    """
    import json
    if not HISTORY_DIR.exists():
        return []
    itens = []
    for d in HISTORY_DIR.iterdir():
        if not d.is_dir():
            continue
        meta = {"pasta": d.name, "data": "", "caso": "", "tempo_execucao": "", "n_arquivos": 0}
        mp = d / "_meta.json"
        if mp.exists():
            try:
                with open(mp, encoding="utf-8") as f:
                    meta.update(json.load(f))
            except Exception:
                pass
        meta["_mtime"] = d.stat().st_mtime
        itens.append(meta)
    itens.sort(key=lambda m: m.get("_mtime", 0), reverse=True)
    return itens


def restaurar_historico_para_output(nome_backup: str) -> bool:
    """
    Copia o conteúdo de um backup para a pasta output (para visualização),
    sem removê-lo do histórico. Limpa o output atual antes. Retorna True se ok.
    """
    origem = HISTORY_DIR / nome_backup
    if not origem.exists():
        return False
    clear_output_directory()
    for item in origem.iterdir():
        if item.name == "_meta.json":
            continue
        if item.is_dir():
            shutil.copytree(item, OUTPUT_DIR / item.name)
        else:
            shutil.copy2(item, OUTPUT_DIR / item.name)
    return True


def _processar_lote_cenarios(
    carga_p: pd.DataFrame,
    gerns_p: pd.DataFrame,
    gersim_lote: pd.DataFrame,
    limites_p: pd.DataFrame,
    mmgd_p: pd.DataFrame,
    tabela_pesos: pd.DataFrame | None,
    writers=None,
    formato_wide: bool = False,
) -> pd.DataFrame | None:
    """Executa o pipeline de balanço e corte para um lote específico de cenários."""
    # 2. gera_geracao
    geracao = gera_geracao(gerns_p, gersim_lote, mmgd_p)

    # 3. ajustar_subsistema_e_somar_sin
    geracao = ajustar_subsistema_e_somar_sin(geracao)

    # 4. gera_base_com_carga_e_limites
    df_ger = gera_base_com_carga_e_limites(geracao, carga_p, limites_p)
    del geracao

    # 5. gera_base_aberta
    df_base = gera_base_aberta(df_ger)
    del df_ger

    # 6. calcula_balanco
    df_bal = calcula_balanco(df_base)
    _downcast_float64_cols(df_bal)

    # 7. categoriza_corte
    df_corte = categoriza_corte(df_bal)
    _downcast_float64_cols(df_corte)
    del df_bal

    # 8. aplica_corte
    df_com_corte = aplica_corte(df_base, df_corte)
    _downcast_float64_cols(df_com_corte)
    del df_base, df_corte

    # 9. recalcula_balanco
    df_recalc = recalcula_balanco(df_com_corte)
    _downcast_float64_cols(df_recalc)
    del df_com_corte

    # 10. distribui_UHE
    df_uhe = distribui_UHE(df_recalc)
    _downcast_float64_cols(df_uhe)
    del df_recalc

    # 11. distribui_UTE
    df_ute = distribui_UTE(df_uhe)
    _downcast_float64_cols(df_ute)
    del df_uhe

    # 12. gera_base_com_corte
    df_agrup = gera_base_com_corte(df_ute, carga_p)
    _downcast_float64_cols(df_agrup)
    del df_ute

    # 13. realoca_geracoes
    df_redist = realoca_geracoes(df_agrup)
    _downcast_float64_cols(df_redist)
    del df_agrup

    # 14. gera_base_final
    #     Se writers fornecido: escreve em streaming (retorna None, baixo pico de RAM).
    #     Se formato_wide=True: grava formato largo (3M linhas), sem melt.
    df_final = gera_base_final(df_redist, tabela_pesos=tabela_pesos, writers=writers,
                               formato_wide=formato_wide)
    del df_redist

    return df_final


def process_single_period(carga: pd.DataFrame, gerns: pd.DataFrame,
                          gersim: pd.DataFrame, limites: pd.DataFrame,
                          mmgd: pd.DataFrame, ano: int, mes: int,
                          writers: IncrementalParquetWriters | None = None,
                          batch_size: int = 20,
                          formato_wide: bool = False) -> pd.DataFrame | None:
    """
    Executa o pipeline completo para um único período (ANO, MES).
    
    Para grandes volumes de cenários (ex: 100 séries em gersim), o processamento
    é realizado em lotes de cenários com escrita incremental direta nos Parquets,
    evitando estouro de memória RAM.
    """
    # 1. Filtrar todos os DataFrames para o período
    carga_p = filter_by_period(carga, ano, mes)
    gerns_p = filter_by_period(gerns, ano, mes)
    gersim_p = filter_by_period(gersim, ano, mes)
    mmgd_p = filter_by_period(mmgd, ano, mes)

    if {"ANO", "MES"}.issubset(limites.columns):
        limites_p = filter_by_period(limites, ano, mes)
    else:
        limites_p = limites

    # Tabela global de pesos dos cenários do período
    tabela_pesos = calcular_tabela_pesos_cenarios(gerns_p, gersim_p, mmgd_p)

    cenarios_gersim = gersim_p["CENARIO"].drop_duplicates().tolist() if "CENARIO" in gersim_p.columns else []

    # Processamento em lotes quando há muitas séries em gersim (ex: 100 séries)
    if len(cenarios_gersim) > batch_size:
        total = len(cenarios_gersim)
        num_lotes = (total + batch_size - 1) // batch_size
        chunks_resultado = []

        for lote_idx in range(num_lotes):
            inicio = lote_idx * batch_size
            fim = min(inicio + batch_size, total)
            lote_series = cenarios_gersim[inicio:fim]
            gersim_lote = gersim_p[gersim_p["CENARIO"].isin(lote_series)].copy()

            df_lote = _processar_lote_cenarios(
                carga_p, gerns_p, gersim_lote, limites_p, mmgd_p, tabela_pesos,
                writers=writers, formato_wide=formato_wide,
            )
            del gersim_lote

            if writers is not None:
                # streaming ja escreveu dentro de gera_base_final; df_lote e None
                del df_lote
                gc.collect()
            else:
                chunks_resultado.append(df_lote)

        del carga_p, gerns_p, gersim_p, mmgd_p, limites_p, tabela_pesos
        gc.collect()

        if writers is not None:
            return None
        return pd.concat(chunks_resultado, ignore_index=True) if chunks_resultado else pd.DataFrame()

    # Caso padrão: lote único
    df_final = _processar_lote_cenarios(
        carga_p, gerns_p, gersim_p, limites_p, mmgd_p, tabela_pesos,
        writers=writers, formato_wide=formato_wide,
    )
    del carga_p, gerns_p, gersim_p, mmgd_p, limites_p, tabela_pesos
    gc.collect()

    if writers is not None:
        # streaming ja escreveu dentro de gera_base_final; df_final e None
        del df_final
        gc.collect()
        return None

    return df_final


def write_period_by_subsistema(df: pd.DataFrame, writers: IncrementalParquetWriters) -> None:
    """
    Escreve os dados de um período, separando por subsistema.
    Ignora subsistemas agregados (NE+N, SE+S).
    """
    if "SUBSISTEMA" not in df.columns:
        raise ValueError("DataFrame não contém coluna SUBSISTEMA")

    for subsistema, grupo in df.groupby("SUBSISTEMA", observed=True):
        writers.write(grupo, str(subsistema))
        del grupo
    gc.collect()


# ===========================================================================
# Função principal — processamento por período
# ===========================================================================

def main():

    try:
        carga, gerns, gersim, limites, mmgd = get_data()
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)

    print("Leitura concluída:")
    print(f"  carga   : {carga.shape}")
    print(f"  gerns   : {gerns.shape}")
    print(f"  gersim  : {gersim.shape}")
    print(f"  limites : {limites.shape}")
    print(f"  mmgd    : {mmgd.shape}")

    # Validar antes de apagar saídas anteriores. Assim, dados de entrada
    # inconsistentes não destroem uma execução válida já existente.
    val_errors = validate_input_dataframes(carga, gerns, gersim, limites, mmgd)
    if val_errors:
        print("Erros de validação nos arquivos de entrada:", file=sys.stderr)
        for err in val_errors:
            clean_err = err.replace("**", "")
            print(f"  - {clean_err}", file=sys.stderr)
        sys.exit(1)

    # Limpar arquivos de output anteriores
    clear_output_directory()

    # Extrair períodos únicos
    periodos = get_unique_periods(carga, gerns, gersim, mmgd)
    total_periodos = len(periodos)
    print(f"Processando {total_periodos} períodos...")

    # Inicializar escritores incrementais (um por subsistema)
    writers = IncrementalParquetWriters(OUTPUT_DIR)

    try:
        for idx, (ano, mes) in enumerate(periodos, 1):
            print(f"  Período {idx}/{total_periodos}: {mes:02d}/{ano}")

            # Processar período completo
            df_periodo = process_single_period(
                carga, gerns, gersim, limites, mmgd, ano, mes, writers=writers
            )

            # Escrever incrementalmente por subsistema se não tiver sido gravado diretamente por lotes
            if df_periodo is not None:
                write_period_by_subsistema(df_periodo, writers)
                del df_periodo
                gc.collect()

    finally:
        # Garantir que os arquivos sejam finalizados
        writers.close_all()

    print("Processamento concluído!")


if __name__ == "__main__":
    main()
