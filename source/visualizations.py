"""
Modulo: visualizations.py
Descricao: Funcoes de visualizacao para resultados de curtailment.

Le dados da estrutura hierarquica:
  output/{SUBSISTEMA}/{ANO}/{MES}/

Uso via import pelo app Streamlit principal.
"""
from __future__ import annotations

from pathlib import Path
import gc

import altair as alt
import pandas as pd
import streamlit as st

import engine


# =============================================================================
# TEMA ALTAIR - CENTRALIZACAO DE LEGENDAS
# =============================================================================

if "centered_legend" not in alt.theme.names():
    @alt.theme.register("centered_legend", enable=True)
    def _centered_legend_theme():
        return {
            "config": {
                "legend": {
                    "layout": {
                        "top": {"anchor": "middle"},
                        "bottom": {"anchor": "middle"},
                    }
                }
            }
        }
else:
    alt.theme.enable("centered_legend")


SCRIPT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SCRIPT_DIR.parent / "output"

MONTHS = {
    1: "janeiro", 2: "fevereiro", 3: "março", 4: "abril",
    5: "maio", 6: "junho", 7: "julho", 8: "agosto",
    9: "setembro", 10: "outubro", 11: "novembro", 12: "dezembro",
}

MONTH_AXIS_LABEL_EXPR = (
    "datum.value == 1 ? 'jan' : datum.value == 2 ? 'fev' : "
    "datum.value == 3 ? 'mar' : datum.value == 4 ? 'abr' : "
    "datum.value == 5 ? 'mai' : datum.value == 6 ? 'jun' : "
    "datum.value == 7 ? 'jul' : datum.value == 8 ? 'ago' : "
    "datum.value == 9 ? 'set' : datum.value == 10 ? 'out' : "
    "datum.value == 11 ? 'nov' : datum.value == 12 ? 'dez' : ''"
)

# Subsistemas esperados na nova estrutura
SUBSISTEMAS = ["SIN", "SUDESTE", "SUL", "NORDESTE", "NORTE"]

VARIABLE_LABELS = {
    "CORTE CONFIABILIDADE": "Confiabilidade",
    "CORTE ENERGETICO": "Energético",
    "CORTE EOL": "Eólica",
    "CORTE UFV": "Solar",
    "CORTE TOTAL": "Total",
    "CORTE DIST": "Distribuição",
}

COLORS = {
    "CORTE CONFIABILIDADE": "#df45ad",
    "CORTE ENERGETICO": "#7650c7",
    "CORTE EOL": "#10863b",
    "CORTE UFV": "#dfb800",
    "CORTE TOTAL": "#132bab",
    "CORTE DIST": "#e67e22",
}

LEFT_PAIR = ["CORTE CONFIABILIDADE", "CORTE ENERGETICO", "CORTE DIST"]
RIGHT_PAIR = ["CORTE EOL", "CORTE UFV", "CORTE DIST"]
PERMANENCE_VARIABLES = ["CORTE DIST", "CORTE CONFIABILIDADE", "CORTE ENERGETICO", "CORTE TOTAL"]

# Variáveis que qualificam o fechamento do balanço. Elas são gravadas no
# curtailment.parquet detalhado, mas não integram as séries de corte.
DIAGNOSTIC_VARIABLES = [
    "DEFICIT",
    "CORTE DIST",
    "VIOLACAO_LIMITE_NE",
    "VIOLACAO_LIMITE_NNE",
]

DIAGNOSTIC_LABELS = {
    "DEFICIT": "Déficit",
    "CORTE DIST": "Corte na distribuição (diagnóstico)",
    "VIOLACAO_LIMITE_NE": "Violação do limite do NE",
    "VIOLACAO_LIMITE_NNE": "Violação do limite N+NE",
}

DIAGNOSTIC_COLORS = {
    "DEFICIT": "#c0392b",
    "CORTE DIST": "#e67e22",
    "VIOLACAO_LIMITE_NE": "#8e44ad",
    "VIOLACAO_LIMITE_NNE": "#2980b9",
}

BAR_SIZE = 24
BAR_STEP = 32

GENERATION_SOURCES = ["EOL", "MMGD", "PCH", "PCT", "UFV", "UHE", "UTE"]
BALANCE_STACK_SOURCES = [
    "PCH", "PCT", "MMGD", "UFV", "EOL", "UTE", "UHE", "DEFICIT", "CORTE DIST",
]
GENERATION_LABELS = {
    "EOL": "Eólica",
    "MMGD": "MMGD",
    "PCH": "PCH",
    "PCT": "PCT",
    "UFV": "Solar",
    "UHE": "Hidráulica",
    "UTE": "Térmica",
    "DEFICIT": "Déficit",
    "CORTE DIST": "Corte Distribuição",
}
GENERATION_COLORS = {
    "EOL": "#10863b",
    "MMGD": "#E66C37",
    "PCH": "#173d7a",
    "PCT": "#CCCCCC",
    "UFV": "#dfb800",
    "UHE": "#0066cc",
    "UTE": "#666666",
    "DEFICIT": "#ED1929",
    "CORTE DIST": "#9A3412",
}
CARGA_COLOR = "#172554"

# O writer usa o sabor Spark do Parquet, que substitui espacos por underscore
# nos nomes de colunas. A interface mantem os nomes legiveis internamente.
BALANCE_VALUE_COLUMNS = [
    "CARGA",
    *GENERATION_SOURCES,
    *[f"{fonte} {limite}" for fonte in GENERATION_SOURCES for limite in ["MINIMO", "MAXIMO"]],
    "CORTE EOL",
    "CORTE UFV",
    "CORTE ENERGETICO",
    "CORTE CONFIABILIDADE",
    "CORTE_CONF_POR_NE",
    "CORTE_CONF_POR_NNE",
    "DEFICIT",
    "CORTE DIST",
    "VIOLACAO_LIMITE_NE",
    "VIOLACAO_LIMITE_NNE",
    "BALANCO_ENERGETICO_SIN",
    "BALANCO_ELETRICO_NNE",
    "BALANCO_ELETRICO_NE",
]
BALANCE_COLUMN_RENAMES = {
    column.replace(" ", "_"): column
    for column in BALANCE_VALUE_COLUMNS
    if " " in column
}

BALANCE_EVENT_LABELS = {
    "CORTE CONFIABILIDADE": "Corte de confiabilidade",
    "CORTE_CONF_POR_NE": "Confiabilidade por limite NE",
    "CORTE_CONF_POR_NNE": "Confiabilidade por limite NNE",
    "CORTE ENERGETICO": "Corte energético",
    "ENERGETICO_MAIOR": "Energético maior que confiabilidade",
    "DEFICIT": "Déficit",
    "CORTE DIST": "CORTE DIST",
}
BALANCE_HOURLY_LABELS = {
    "CORTE ENERGETICO": "Corte energético",
    "CORTE CONFIABILIDADE": "Corte de confiabilidade",
    "DEFICIT": "Déficit",
    "CORTE DIST": "CORTE DIST",
}
BALANCE_HOURLY_COLORS = {
    "CORTE ENERGETICO": "#7650c7",
    "CORTE CONFIABILIDADE": "#df45ad",
    "DEFICIT": "#c0392b",
    "CORTE DIST": "#e67e22",
}

EVENT_EPSILON_MW = 0.005


# =============================================================================
# FUNCOES UTILITARIAS
# =============================================================================

def output_available() -> bool:
    """Verifica se os arquivos de output estão disponíveis (nova estrutura)."""
    for sub in SUBSISTEMAS:
        if (OUTPUT_DIR / sub).is_dir():
            return True
    return False


def listar_subsistemas_disponiveis() -> list[str]:
    """Retorna lista de subsistemas com dados disponiveis."""
    disponiveis = []
    for sub in SUBSISTEMAS:
        if (OUTPUT_DIR / sub).is_dir():
            disponiveis.append(sub)
    return disponiveis


def listar_anos(subsistema: str) -> list[int]:
    """Retorna lista de anos disponiveis para um subsistema."""
    sub_dir = OUTPUT_DIR / subsistema
    if not sub_dir.is_dir():
        return []
    
    anos = []
    for item in sub_dir.iterdir():
        if item.is_dir() and item.name.isdigit():
            anos.append(int(item.name))
    return sorted(anos)


def listar_meses(subsistema: str, ano: int) -> list[int]:
    """Retorna lista de meses disponiveis para um subsistema e ano."""
    ano_dir = OUTPUT_DIR / subsistema / str(ano)
    if not ano_dir.is_dir():
        return []
    
    meses = []
    for item in ano_dir.iterdir():
        if item.is_dir() and item.name.isdigit():
            meses.append(int(item.name))
    return sorted(meses)


def month_label(month: int) -> str:
    return MONTHS.get(int(month), str(month))


def format_number(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def render_centered_legend(
    items: list[tuple[str, str] | tuple[str, str, str]],
) -> None:
    """Renderiza uma legenda horizontal centralizada acima do grafico."""
    labels = []
    for item in items:
        label, color, *marker = item
        symbol = (
            f"<span style='width:18px;height:0;border-top:3px solid {color};display:inline-block;'></span>"
            if marker and marker[0] == "line"
            else f"<span style='width:10px;height:10px;border-radius:50%;background:{color};display:inline-block;'></span>"
        )
        labels.append(
            "<span style='display:inline-flex;align-items:center;gap:6px;margin:0 10px 6px;'>"
            f"{symbol}{label}</span>"
        )
    st.markdown(
        f"<div style='display:flex;justify-content:center;flex-wrap:wrap;font-size:0.82rem;'>{''.join(labels)}</div>",
        unsafe_allow_html=True,
    )


def selected_option(
    key: str,
    options: list,
    *,
    preferred: object | None = None,
    use_last: bool = False,
):
    """Mantem a selecao atual valida quando um filtro anterior muda."""
    if not options:
        return None

    default = preferred if preferred in options else options[-1] if use_last else options[0]
    value = st.session_state.get(key, default)
    if value not in options:
        st.session_state[key] = default
        return default
    return value


# =============================================================================
# FUNCOES DE LEITURA (nova estrutura hierarquica)
# =============================================================================

@st.cache_data(show_spinner=False)
def read_cortes_mensais(subsistema: str, ano: int) -> pd.DataFrame:
    """Le cortes mensais de um subsistema/ano."""
    path = OUTPUT_DIR / subsistema / str(ano) / "cortes_mensais.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


@st.cache_data(show_spinner=False)
def read_curva_permanencia_anual(subsistema: str, ano: int) -> pd.DataFrame:
    """Le curva de permanencia anual de um subsistema/ano."""
    path = OUTPUT_DIR / subsistema / str(ano) / "curva_permanencia_anual.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


@st.cache_data(show_spinner=False)
def read_cortes_por_hora(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Le cortes por hora de um subsistema/ano/mes."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "cortes_por_hora.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


@st.cache_data(show_spinner=False)
def read_cortes_por_hora_perfil(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Le cortes por hora por perfil de um subsistema/ano/mes."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "cortes_por_hora_perfil.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


@st.cache_data(show_spinner=False)
def read_curva_permanencia_mensal(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Le curva de permanencia mensal de um subsistema/ano/mes."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "curva_permanencia_mensal.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


@st.cache_data(show_spinner=False)
def read_curtailment_detalhado(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Lê o resultado horário por cenário e perfil de carga."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "curtailment.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


@st.cache_data(show_spinner=False)
def read_balanco(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Le o balanco por cenario, perfil de carga e hora."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "balanco.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path).rename(columns=BALANCE_COLUMN_RENAMES)


# =============================================================================
# AGREGACOES DE DADOS
# =============================================================================

@st.cache_data(show_spinner="Carregando cortes mensais...")
def aggregate_monthly_mwmed(subsistema: str, ano: int) -> pd.DataFrame:
    """Agrega dados de cortes mensais MWmed para um subsistema/ano."""
    df = read_cortes_mensais(subsistema, ano)
    if df.empty:
        return pd.DataFrame()
    
    # Converter VARIAVEL para string (evitar problemas com categoricas)
    df["VARIAVEL"] = df["VARIAVEL"].astype(str)
    
    # Filtrar variaveis de interesse (Confiabilidade, Energético, Eólica, Solar e Distribuição)
    target_vars = list(dict.fromkeys(LEFT_PAIR + RIGHT_PAIR))
    df = df[df["VARIAVEL"].isin(target_vars)].copy()
    if df.empty:
        return pd.DataFrame()
    
    df["SUBSISTEMA"] = subsistema
    
    return df[["SUBSISTEMA", "ANO", "MES", "VARIAVEL", "Corte_MWmed"]].rename(
        columns={"Corte_MWmed": "VALOR"}
    )


@st.cache_data(show_spinner="Carregando dados por hora...")
def aggregate_month_hour(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Agrega dados de cortes por hora para um subsistema/ano/mes."""
    df = read_cortes_por_hora(subsistema, ano, mes)
    if df.empty:
        return pd.DataFrame()
    
    # Converter VARIAVEL para string (evitar problemas com categoricas)
    df["VARIAVEL"] = df["VARIAVEL"].astype(str)
    
    # Filtrar variaveis de interesse
    target_vars = list(dict.fromkeys(LEFT_PAIR + RIGHT_PAIR))
    df = df[df["VARIAVEL"].isin(target_vars)].copy()
    if df.empty:
        return pd.DataFrame()
    
    df["SUBSISTEMA"] = subsistema
    
    return df[["SUBSISTEMA", "ANO", "MES", "HORA", "VARIAVEL", "Corte_Ponderado"]].rename(
        columns={"Corte_Ponderado": "VALOR"}
    )


@st.cache_data(show_spinner="Carregando dados por perfil...")
def aggregate_profile(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Agrega dados de cortes por hora por perfil para um subsistema/ano/mes."""
    df = read_cortes_por_hora_perfil(subsistema, ano, mes)
    if df.empty:
        return pd.DataFrame()
    
    # Converter VARIAVEL para string (evitar problemas com categoricas)
    df["VARIAVEL"] = df["VARIAVEL"].astype(str)
    
    # Filtrar variaveis de interesse
    target_vars = list(dict.fromkeys(LEFT_PAIR + RIGHT_PAIR))
    df = df[df["VARIAVEL"].isin(target_vars)].copy()
    if df.empty:
        return pd.DataFrame()
    
    df["SUBSISTEMA"] = subsistema
    
    return df[["SUBSISTEMA", "ANO", "MES", "HORA", "PERFIL_CARGA", "VARIAVEL", "Corte_Ponderado"]].rename(
        columns={"Corte_Ponderado": "VALOR"}
    )



@st.cache_data(show_spinner="Carregando curva de permanência anual...")
def aggregate_permanence_annual(subsistema: str, ano: int) -> pd.DataFrame:
    """Agrega dados de curva de permanencia anual."""
    df = read_curva_permanencia_anual(subsistema, ano)
    if df.empty:
        return pd.DataFrame()
    
    # Filtrar variaveis de permanencia (converter para string para evitar problemas com categoricas)
    df["VARIAVEL"] = df["VARIAVEL"].astype(str)
    df = df[df["VARIAVEL"].isin(PERMANENCE_VARIABLES)].copy()
    
    if df.empty:
        return pd.DataFrame()
    
    df["SUBSISTEMA"] = subsistema
    df["PERCENTUAL"] = df["PercAcumFinalPond_tdsHoras"] * 100
    
    # Amostragem para reduzir pontos no grafico
    df["BIN"] = (df["PERCENTUAL"] * 4).round() / 4
    sampled = (
        df.groupby(["SUBSISTEMA", "ANO", "VARIAVEL", "BIN"], observed=True)
        .agg(PERCENTUAL=("PERCENTUAL", "mean"), VALOR=("VALOR", "max"))
        .reset_index()
    )
    
    return sampled


@st.cache_data(show_spinner="Carregando curva de permanência mensal...")
def aggregate_permanence_monthly(subsistema: str, ano: int, mes: int) -> pd.DataFrame:
    """Agrega dados de curva de permanencia mensal."""
    df = read_curva_permanencia_mensal(subsistema, ano, mes)
    if df.empty:
        return pd.DataFrame()
    
    # Filtrar variaveis de permanencia (converter para string para evitar problemas com categoricas)
    df["VARIAVEL"] = df["VARIAVEL"].astype(str)
    df = df[df["VARIAVEL"].isin(PERMANENCE_VARIABLES)].copy()
    
    if df.empty:
        return pd.DataFrame()
    
    df["SUBSISTEMA"] = subsistema
    df["PERCENTUAL"] = df["PercAcumFinalPond_tdsHoras"] * 100
    
    # Amostragem para reduzir pontos no grafico
    df["BIN"] = (df["PERCENTUAL"] * 4).round() / 4
    sampled = (
        df.groupby(["SUBSISTEMA", "ANO", "MES", "VARIAVEL", "BIN"], observed=True)
        .agg(PERCENTUAL=("PERCENTUAL", "mean"), VALOR=("VALOR", "max"))
        .reset_index()
    )
    
    return sampled


# =============================================================================
# FUNCOES DE GRAFICO
# =============================================================================

def prepare_bar_data(df: pd.DataFrame, x_field: str, variables: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Prepara dados para grafico de barras empilhadas."""
    data = df[df["VARIAVEL"].isin(variables)].copy()
    data["VARIAVEL_LABEL"] = data["VARIAVEL"].map(VARIABLE_LABELS)
    data["COLOR"] = data["VARIAVEL"].map(COLORS)
    data["STACK_ORDER"] = data["VARIAVEL"].map({v: i for i, v in enumerate(variables)})
    data = data.sort_values([x_field, "STACK_ORDER"])
    data["STACK_TOP"] = data.groupby(x_field, sort=False)["VALOR"].cumsum()
    data["STACK_BOTTOM"] = data["STACK_TOP"] - data["VALOR"]
    data["STACK_MIDDLE"] = data["STACK_BOTTOM"] + (data["VALOR"] / 2)
    data["LABEL"] = data["VALOR"].map(format_number)
    
    totals = data.groupby(x_field, as_index=False)["VALOR"].sum()
    totals["LABEL"] = totals["VALOR"].map(format_number)
    
    return data, totals


def stacked_bar_chart(
    data: pd.DataFrame, 
    totals: pd.DataFrame, 
    x_field: str, 
    x_title: str, 
    y_title: str, 
    variables: list[str],
    is_month: bool = False,
    height: int = 380,
) -> alt.Chart:
    """Cria grafico de barras empilhadas."""
    domain = [VARIABLE_LABELS[v] for v in variables]
    color_range = [COLORS[v] for v in variables]
    
    max_total = max(float(totals["VALOR"].max()), 1.0)
    segment_cutoff = max_total * 0.08
    
    if is_month:
        x_encoding = alt.X(
            f"{x_field}:Q",
            title=x_title,
            scale=alt.Scale(domain=[0.5, 12.5]),
            axis=alt.Axis(
                values=list(range(1, 13)), 
                labelExpr=MONTH_AXIS_LABEL_EXPR, 
                labelAngle=-45, 
                labelFontSize=11,
                titleFontSize=13
            ),
        )
    else:
        x_encoding = alt.X(
            f"{x_field}:O",
            title=x_title,
            axis=alt.Axis(labelAngle=0, labelFontSize=11, titleFontSize=13),
        )
    
    bar_size = BAR_SIZE if is_month else 24
    selection = alt.selection_point(fields=["VARIAVEL_LABEL"], bind="legend")
    legend = alt.Legend(
        title=None,
        orient="top",
        direction="horizontal",
        labelFontSize=11,
        symbolSize=100,
        symbolType="circle",
        padding=10,
        columnPadding=16,
    )

    bars = alt.Chart(data).mark_bar(size=bar_size).encode(
        x=x_encoding,
        y=alt.Y(
            "STACK_TOP:Q",
            title=y_title,
            axis=alt.Axis(
                grid=True, 
                labelFontSize=11, 
                titleFontSize=13,
                labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
            )
        ),
        y2=alt.Y2("STACK_BOTTOM:Q"),
        color=alt.Color(
            "VARIAVEL_LABEL:N", 
            scale=alt.Scale(domain=domain, range=color_range), 
            legend=legend
        ),
        opacity=alt.condition(selection, alt.value(1.0), alt.value(0.15)),
        tooltip=[
            alt.Tooltip("VARIAVEL_LABEL:N", title="Tipo"),
            alt.Tooltip("VALOR:Q", title=y_title, format=",.2f"),
        ],
    )
    
    layers = [bars]

    # Evita camadas Altair vazias: além de não acrescentarem informação, elas
    # provocam avisos de escala infinita quando todos os valores são zero.
    visible_segments = data[data["VALOR"] > segment_cutoff]
    if not visible_segments.empty:
        segment_labels = alt.Chart(visible_segments).mark_text(
            align="center",
            baseline="middle",
            color="white",
            fontWeight="bold",
            fontSize=10,
            angle=270,
        ).encode(
            x=x_encoding,
            y=alt.Y("STACK_MIDDLE:Q"),
            text="LABEL:N",
            opacity=alt.condition(selection, alt.value(1.0), alt.value(0.0)),
            tooltip=alt.value(None),
        )
        layers.append(segment_labels)

    visible_totals = totals[totals["VALOR"] > 0]
    if not visible_totals.empty:
        total_labels = alt.Chart(visible_totals).mark_text(
            dy=-8,
            fontSize=11,
            fontWeight="bold",
            color="#333",
        ).encode(
            x=x_encoding,
            y=alt.Y("VALOR:Q"),
            text="LABEL:N",
            tooltip=alt.value(None),
        )
        layers.append(total_labels)

    return alt.layer(*layers).add_params(selection).properties(height=height)


def paired_bar_view(
    df: pd.DataFrame,
    x_field: str,
    x_title: str,
    y_title: str,
    is_month: bool = False,
    vertical: bool = False,
) -> None:
    """Exibe os pares de cortes em duas colunas ou em sequencia vertical."""

    def render_chart(variables: list[str], empty_message: str) -> None:
        data, totals = prepare_bar_data(df, x_field, variables)
        if data.empty:
            st.info("Sem dados")
        elif data["VALOR"].abs().max() == 0:
            st.info(empty_message)
        else:
            chart = stacked_bar_chart(
                data, totals, x_field, x_title, y_title, variables, is_month
            )
            st.altair_chart(chart, width="stretch")

    charts = [
        (
            LEFT_PAIR,
            "Não houve corte de confiabilidade, energético ou distribuição neste recorte.",
        ),
        (
            RIGHT_PAIR,
            "Não houve corte eólico, solar ou distribuição neste recorte.",
        ),
    ]

    if vertical:
        for position, (variables, empty_message) in enumerate(charts):
            if position:
                st.markdown("<hr style='margin: 1.5rem 0; border: none; border-top: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
            render_chart(variables, empty_message)
        return

    col1, col2 = st.columns(2)
    with col1:
        render_chart(*charts[0])
    with col2:
        render_chart(*charts[1])


def permanence_chart(df: pd.DataFrame) -> alt.Chart:
    """Cria grafico de curva de permanencia com legenda interativa (Opcao A)."""
    df = df.copy()
    df["VARIAVEL_LABEL"] = df["VARIAVEL"].map(VARIABLE_LABELS)
    
    # Ordem de z-index: CORTE DIST desenhado primeiro (no fundo), depois Confiabilidade, Energético e Total
    order_z = {
        "CORTE DIST": 1,
        "CORTE CONFIABILIDADE": 2,
        "CORTE ENERGETICO": 3,
        "CORTE TOTAL": 4,
    }
    df["_z"] = df["VARIAVEL"].map(order_z).fillna(99)
    df = df.sort_values(["_z", "PERCENTUAL"], ignore_index=True)
    
    # Manter domain e color_range alinhados às variáveis presentes
    legend_order = ["CORTE TOTAL", "CORTE ENERGETICO", "CORTE CONFIABILIDADE", "CORTE DIST"]
    vars_presentes = [v for v in legend_order if v in df["VARIAVEL"].unique()]
    if not vars_presentes:
        vars_presentes = [v for v in PERMANENCE_VARIABLES if v in df["VARIAVEL"].unique()]
    if not vars_presentes:
        vars_presentes = PERMANENCE_VARIABLES
    domain = [VARIABLE_LABELS[v] for v in vars_presentes]
    color_range = [COLORS[v] for v in vars_presentes]
    
    selection = alt.selection_point(fields=["VARIAVEL_LABEL"], bind="legend")
    legend = alt.Legend(
        title=None,
        orient="top",
        direction="horizontal",
        labelFontSize=11,
        symbolSize=100,
        symbolType="stroke",
        padding=10,
        columnPadding=16,
    )

    chart = alt.Chart(df).mark_line(size=2.5).encode(
        x=alt.X(
            "PERCENTUAL:Q", 
            title="% das horas", 
            scale=alt.Scale(domain=[0, 100]), 
            axis=alt.Axis(format=".0f", labelExpr="datum.label + '%'", tickCount=6, labelFontSize=12)
        ),
        y=alt.Y(
            "VALOR:Q", 
            title="MW", 
            axis=alt.Axis(
                grid=True, 
                labelFontSize=12, 
                titleFontSize=13,
                labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
            )
        ),
        color=alt.Color(
            "VARIAVEL_LABEL:N", 
            scale=alt.Scale(domain=domain, range=color_range), 
            legend=legend
        ),
        opacity=alt.condition(selection, alt.value(1.0), alt.value(0.15)),
        tooltip=[
            alt.Tooltip("VARIAVEL_LABEL:N", title="Tipo"),
            alt.Tooltip("PERCENTUAL:Q", title="% horas", format=".1f"),
            alt.Tooltip("VALOR:Q", title="MW", format=",.0f"),
        ],
    ).add_params(selection).properties(height=450)
    
    return chart


# =============================================================================
# PAGINAS DE VISUALIZACAO
# =============================================================================

def page_monthly_mwmed() -> None:
    """Pagina: Cortes mensais MWmed."""
    subsistemas = listar_subsistemas_disponiveis()
    if not subsistemas:
        st.warning("Nenhum subsistema com dados disponível.")
        return
    
    c1, c2, _, _ = st.columns(4)
    subsistema = c1.selectbox(
        "Subsistema", 
        subsistemas, 
        index=subsistemas.index("SIN") if "SIN" in subsistemas else 0, 
        key="viz_mwmed_sub"
    )
    
    anos = listar_anos(subsistema)
    if not anos:
        st.info("Nenhum ano disponível para este subsistema.")
        return
    
    ano = c2.selectbox("Ano", anos, index=len(anos) - 1, key="viz_mwmed_year")
    
    df = aggregate_monthly_mwmed(subsistema, ano)
    if df.empty:
        st.info("Sem dados para os filtros selecionados.")
        return
    
    df["MES_POS"] = df["MES"]
    paired_bar_view(df, "MES_POS", "", "MWmed", is_month=True)


def page_month_hour() -> None:
    """Pagina: Corte medio por hora do mês."""
    subsistemas = listar_subsistemas_disponiveis()
    if not subsistemas:
        st.warning("Nenhum subsistema com dados disponível.")
        return
    
    c1, c2, c3, _ = st.columns(4)
    subsistema = c1.selectbox(
        "Subsistema", 
        subsistemas, 
        index=subsistemas.index("SIN") if "SIN" in subsistemas else 0, 
        key="viz_hour_sub"
    )
    
    anos = listar_anos(subsistema)
    if not anos:
        st.info("Nenhum ano disponível para este subsistema.")
        return
    
    ano = c2.selectbox("Ano", anos, index=len(anos) - 1, key="viz_hour_year")
    
    meses = listar_meses(subsistema, ano)
    if not meses:
        st.info("Nenhum mês disponível para este ano.")
        return
    
    mes = c3.selectbox("Mês", meses, format_func=month_label, index=0, key="viz_hour_month")
    
    df = aggregate_month_hour(subsistema, ano, mes)
    if df.empty:
        st.info("Sem dados para os filtros selecionados.")
        return
    
    paired_bar_view(df, "HORA", "Hora", "MWh ponderado", vertical=True)


def page_profile() -> None:
    """Pagina: Corte medio por perfil de carga."""
    subsistemas = listar_subsistemas_disponiveis()
    if not subsistemas:
        st.warning("Nenhum subsistema com dados disponível.")
        return
    
    subsistema = selected_option(
        "viz_profile_sub", subsistemas, preferred="SIN"
    )
    anos = listar_anos(subsistema)
    if not anos:
        st.info("Nenhum ano disponível para este subsistema.")
        return

    ano = selected_option("viz_profile_year", anos, use_last=True)
    meses = listar_meses(subsistema, ano)
    if not meses:
        st.info("Nenhum mês disponível para este ano.")
        return

    mes = selected_option("viz_profile_month", meses)
    df = aggregate_profile(subsistema, ano, mes)
    if df.empty:
        st.info("Sem dados para os filtros selecionados.")
        return
    
    perfis = sorted(df["PERFIL_CARGA"].dropna().unique().tolist())
    if not perfis:
        st.info("Nenhum perfil de carga disponível.")
        return
    
    selected_option("viz_profile_perfil", perfis)

    c1, c2, c3, c4 = st.columns(4)
    perfil = c1.selectbox("Perfil", perfis, key="viz_profile_perfil")
    subsistema = c2.selectbox("Subsistema", subsistemas, key="viz_profile_sub")
    ano = c3.selectbox("Ano", anos, key="viz_profile_year")
    mes = c4.selectbox(
        "Mês", meses, format_func=month_label, key="viz_profile_month"
    )
    
    filtered = df[df["PERFIL_CARGA"] == perfil].copy()
    if filtered.empty:
        st.info("Sem dados para o perfil selecionado.")
        return
    
    paired_bar_view(filtered, "HORA", "Hora", "MW médio", vertical=True)


def page_permanence() -> None:
    """Pagina: Curva de permanência anual."""
    subsistemas = listar_subsistemas_disponiveis()
    if not subsistemas:
        st.warning("Nenhum subsistema com dados disponível.")
        return
    
    c1, c2, _, _ = st.columns(4)
    subsistema = c1.selectbox(
        "Subsistema", 
        subsistemas, 
        index=subsistemas.index("SIN") if "SIN" in subsistemas else 0, 
        key="viz_perm_sub"
    )
    
    anos = listar_anos(subsistema)
    if not anos:
        st.info("Nenhum ano disponível para este subsistema.")
        return
    
    ano = c2.selectbox("Ano", anos, index=0, key="viz_perm_year")
    
    df = aggregate_permanence_annual(subsistema, ano)
    if df.empty:
        st.info("Sem dados para os filtros selecionados.")
        return
    
    chart = permanence_chart(df)
    st.altair_chart(chart, width="stretch")


def page_permanence_monthly() -> None:
    """Pagina: Curva de permanência mensal."""
    subsistemas = listar_subsistemas_disponiveis()
    if not subsistemas:
        st.warning("Nenhum subsistema com dados disponível.")
        return
    
    c1, c2, c3, _ = st.columns(4)
    subsistema = c1.selectbox(
        "Subsistema", 
        subsistemas, 
        index=subsistemas.index("SIN") if "SIN" in subsistemas else 0, 
        key="viz_perm_month_sub"
    )
    
    anos = listar_anos(subsistema)
    if not anos:
        st.info("Nenhum ano disponível para este subsistema.")
        return
    
    ano = c2.selectbox("Ano", anos, index=0, key="viz_perm_month_year")
    
    meses = listar_meses(subsistema, ano)
    if not meses:
        st.info("Nenhum mês disponível para este ano.")
        return
    
    mes = c3.selectbox("Mês", meses, format_func=month_label, index=0, key="viz_perm_month_mes")
    
    df = aggregate_permanence_monthly(subsistema, ano, mes)
    if df.empty:
        st.info("Sem dados para os filtros selecionados.")
        return
    
    chart = permanence_chart(df)
    st.altair_chart(chart, width="stretch")


def generation_stack_chart(df: pd.DataFrame) -> alt.Chart:
    """Exibe a geracao realizada por fonte e a carga do cenario filtrado."""
    cols = ["HORA", "CARGA"] + [c for c in BALANCE_STACK_SOURCES if c in df.columns]
    data = df[cols].copy()
    if "CORTE DIST" in data.columns:
        data["CORTE DIST"] = data["CORTE DIST"].fillna(0.0)
        # Ajusta a MMGD para a parcela atendida na rede para que o excedente seja destacado como CORTE DIST
        data["MMGD"] = (data["MMGD"] - data["CORTE DIST"]).clip(lower=0.0)
    else:
        data["CORTE DIST"] = 0.0

    if "DEFICIT" in data.columns:
        data["DEFICIT"] = data["DEFICIT"].fillna(0.0)
    else:
        data["DEFICIT"] = 0.0

    geracao = data.melt(
        id_vars=["HORA", "CARGA"],
        value_vars=BALANCE_STACK_SOURCES,
        var_name="FONTE",
        value_name="GERACAO",
    )
    geracao["ROTULO"] = geracao["FONTE"].map(GENERATION_LABELS)
    geracao["ORDEM"] = geracao["FONTE"].map({
        fonte: i for i, fonte in enumerate(BALANCE_STACK_SOURCES)
    })

    barras = alt.Chart(geracao).mark_bar(size=26).encode(
        x=alt.X("HORA:O", title="Hora"),
        y=alt.Y("GERACAO:Q", title="MW", stack="zero", axis=alt.Axis(grid=True)),
        color=alt.Color(
            "ROTULO:N",
            title=None,
            scale=alt.Scale(
                domain=[GENERATION_LABELS[f] for f in BALANCE_STACK_SOURCES],
                range=[GENERATION_COLORS[f] for f in BALANCE_STACK_SOURCES],
            ),
            legend=None,
        ),
        order=alt.Order("ORDEM:Q"),
        tooltip=[
            alt.Tooltip("HORA:O", title="Hora"),
            alt.Tooltip("ROTULO:N", title="Fonte"),
            alt.Tooltip("GERACAO:Q", title="Geração / Parcela (MW)", format=",.2f"),
            alt.Tooltip("CARGA:Q", title="Carga (MW)", format=",.2f"),
        ],
    )
    carga = alt.Chart(data).mark_line(color=CARGA_COLOR, size=2.5, point=True).encode(
        x=alt.X("HORA:O", title="Hora"),
        y=alt.Y("CARGA:Q", title="MW"),
        tooltip=[
            alt.Tooltip("HORA:O", title="Hora"),
            alt.Tooltip("CARGA:Q", title="Carga (MW)", format=",.2f"),
        ],
    )
    return alt.layer(barras, carga).properties(height=410)


def generation_limits_chart(df: pd.DataFrame, fonte: str) -> alt.Chart:
    """Compara geracao realizada, minimo e maximo de uma fonte."""
    columns = ["HORA", fonte, f"{fonte} MINIMO", f"{fonte} MAXIMO"]
    data = df[columns].copy().rename(columns={
        fonte: "Geracao",
        f"{fonte} MINIMO": "Minimo",
        f"{fonte} MAXIMO": "Maximo",
    })
    series = data.melt(id_vars="HORA", var_name="SERIE", value_name="VALOR")
    rotulo_fonte = GENERATION_LABELS[fonte]
    return alt.Chart(series).mark_line(point=True).encode(
        x=alt.X("HORA:O", title="Hora"),
        y=alt.Y("VALOR:Q", title="Geracao (MW)", axis=alt.Axis(grid=True)),
        color=alt.Color(
            "SERIE:N",
            title=None,
            scale=alt.Scale(
                domain=["Geracao", "Minimo", "Maximo"],
                range=[GENERATION_COLORS[fonte], "#6b7280", "#111827"],
            ),
            legend=None,
        ),
        strokeDash=alt.StrokeDash(
            "SERIE:N",
            legend=None,
            scale=alt.Scale(domain=["Geracao", "Minimo", "Maximo"], range=[[1, 0], [5, 3], [5, 3]]),
        ),
        tooltip=[
            alt.Tooltip("HORA:O", title="Hora"),
            alt.Tooltip("SERIE:N", title="Serie"),
            alt.Tooltip("VALOR:Q", title=f"{rotulo_fonte} (MW)", format=",.2f"),
        ],
    ).properties(height=330)


def cuts_chart(df: pd.DataFrame) -> alt.Chart:
    """Exibe os cortes do cenário e perfil de carga filtrados."""
    data = df[["HORA", "CORTE ENERGETICO", "CORTE CONFIABILIDADE"]].melt(
        id_vars="HORA", var_name="CORTE", value_name="VALOR"
    )
    data["ROTULO"] = data["CORTE"].map({
        "CORTE ENERGETICO": "Corte energético",
        "CORTE CONFIABILIDADE": "Corte de confiabilidade",
    })
    return alt.Chart(data).mark_line(point=True).encode(
        x=alt.X("HORA:O", title="Hora"),
        y=alt.Y("VALOR:Q", title="Corte (MW)", axis=alt.Axis(grid=True)),
        color=alt.Color(
            "ROTULO:N",
            title=None,
            scale=alt.Scale(
                domain=["Corte energético", "Corte de confiabilidade"],
                range=[COLORS["CORTE ENERGETICO"], COLORS["CORTE CONFIABILIDADE"]],
            ),
            legend=None,
        ),
        tooltip=[
            alt.Tooltip("HORA:O", title="Hora"),
            alt.Tooltip("ROTULO:N", title="Tipo"),
            alt.Tooltip("VALOR:Q", title="MW", format=",.2f"),
        ],
    ).properties(height=330)


def page_balance() -> None:
    """Página de balanço para um cenário e perfil de carga específicos."""
    subsistemas = listar_subsistemas_disponiveis()
    if not subsistemas:
        st.warning("Nenhum subsistema com dados disponivel.")
        return

    subsistema = selected_option(
        "viz_generation_sub", subsistemas, preferred="SIN"
    )
    anos = listar_anos(subsistema)
    if not anos:
        st.info("Nenhum ano disponivel para este subsistema.")
        return

    ano = selected_option("viz_generation_year", anos, use_last=True)
    meses = listar_meses(subsistema, ano)
    if not meses:
        st.info("Nenhum mes disponivel para este ano.")
        return

    mes = selected_option("viz_generation_month", meses)

    df = read_balanco(subsistema, ano, mes)
    if df.empty:
        st.info("Execute o processamento novamente para gerar o balanco deste mes.")
        return

    casos = sorted(df["CASO"].dropna().astype(str).unique().tolist())
    if not casos:
        st.info("Nenhum caso disponivel para os filtros selecionados.")
        return

    caso = selected_option("viz_generation_case", casos)
    df_caso = df[df["CASO"].astype(str) == caso].copy()

    cenarios_raw = sorted(df_caso["CENARIO"].dropna().astype(str).unique().tolist())
    if not cenarios_raw:
        st.info("Nenhum cenario disponivel para o caso selecionado.")
        return

    # Decomposição do CENARIO em: Não Simuladas (GERNS), Simuladas (GERSIM) e MMGD
    cenario_map = {}
    for c in cenarios_raw:
        parts = c.split("_")
        if len(parts) == 3:
            cenario_map[c] = (parts[0], parts[1], parts[2])
        elif len(parts) > 3:
            cenario_map[c] = (parts[0], "_".join(parts[1:-1]), parts[-1])
        else:
            cenario_map[c] = (c, "-", "-")

    opts_unsi = sorted(
        list({v[0] for v in cenario_map.values()}),
        key=lambda x: int(x) if x.isdigit() else x,
    )
    cenario_unsi = selected_option("viz_generation_unsi", opts_unsi)

    opts_si = sorted(
        list({v[1] for v in cenario_map.values() if v[0] == cenario_unsi}),
        key=lambda x: int(x) if x.isdigit() else x,
    ) or sorted(
        list({v[1] for v in cenario_map.values()}),
        key=lambda x: int(x) if x.isdigit() else x,
    )
    cenario_si = selected_option("viz_generation_si", opts_si)

    opts_mmgd = sorted(
        list({v[2] for v in cenario_map.values() if v[0] == cenario_unsi and v[1] == cenario_si}),
        key=lambda x: int(x) if x.isdigit() else x,
    ) or sorted(
        list({v[2] for v in cenario_map.values()}),
        key=lambda x: int(x) if x.isdigit() else x,
    )
    cenario_mmgd = selected_option("viz_generation_mmgd", opts_mmgd)

    cenario_sel = f"{cenario_unsi}_{cenario_si}_{cenario_mmgd}"
    if cenario_sel not in cenario_map:
        cenario_sel = cenarios_raw[0]

    df_cenario = df_caso[df_caso["CENARIO"].astype(str) == cenario_sel].copy()

    perfis = sorted(df_cenario["PERFIL_CARGA"].dropna().astype(str).unique().tolist())
    if not perfis:
        st.info("Nenhum perfil de carga disponivel para o cenario selecionado.")
        return

    perfil = selected_option("viz_generation_profile", perfis)

    c1, c2, c3, c4 = st.columns(4)
    subsistema = c1.selectbox("Subsistema", subsistemas, key="viz_generation_sub")
    ano = c2.selectbox("Ano", anos, key="viz_generation_year")
    mes = c3.selectbox(
        "Mês", meses, format_func=month_label, key="viz_generation_month"
    )
    caso = c4.selectbox("Caso", casos, key="viz_generation_case")

    c5, c6, c7, c8 = st.columns(4)
    cenario_unsi = c5.selectbox(
        "Cenário Não Simuladas",
        opts_unsi,
        key="viz_generation_unsi",
        help="Cenário de usinas não simuladas individualmente (Eólica e Solar centralizadas em gerns.csv).",
    )
    cenario_si = c6.selectbox(
        "Cenário Simuladas",
        opts_si,
        key="viz_generation_si",
        help="Cenário de usinas simuladas individualmente (Hidro e Térmica em gersim.csv).",
    )
    cenario_mmgd = c7.selectbox(
        "Cenário MMGD",
        opts_mmgd,
        key="viz_generation_mmgd",
        help="Cenário de micro e minigeração distribuída (mmgd.csv).",
    )
    perfil = c8.selectbox("Perfil de Carga", perfis, key="viz_generation_profile")

    filtered = df_cenario[
        df_cenario["PERFIL_CARGA"].astype(str) == perfil
    ].sort_values("HORA").copy()
    if filtered.empty:
        st.info("Sem dados para o cenario e perfil selecionados.")
        return

    if "CORTE DIST" not in filtered.columns:
        filtered["CORTE DIST"] = 0.0
    filtered["CORTE DIST"] = filtered["CORTE DIST"].fillna(0.0)

    st.markdown("**Balanço Energético**")
    render_centered_legend([
        *[(GENERATION_LABELS[fonte], GENERATION_COLORS[fonte]) for fonte in BALANCE_STACK_SOURCES],
        ("Carga", CARGA_COLOR, "line"),
    ])
    st.altair_chart(generation_stack_chart(filtered), width="stretch")

    col_fonte, col_cortes = st.columns(2)
    with col_fonte:
        st.markdown("**Geração por Fonte**")
        fonte = st.selectbox(
            "Fonte de geração",
            GENERATION_SOURCES,
            format_func=lambda value: GENERATION_LABELS[value],
            key="viz_generation_source",
        )
        render_centered_legend([
            ("Geração", GENERATION_COLORS[fonte]),
            ("Mínimo", "#6b7280"),
            ("Máximo", "#111827"),
        ])
        st.altair_chart(generation_limits_chart(filtered, fonte), width="stretch")
    with col_cortes:
        st.markdown("**Cortes**")
        st.markdown("<div style='height:2.35rem'></div>", unsafe_allow_html=True)
        render_centered_legend([
            ("Corte energético", COLORS["CORTE ENERGETICO"]),
            ("Corte de confiabilidade", COLORS["CORTE CONFIABILIDADE"]),
        ])
        st.altair_chart(cuts_chart(filtered), width="stretch")

    with st.expander("Dados horarios do cenario"):
        table_columns = [
            "HORA", "CARGA", *GENERATION_SOURCES, "DEFICIT", "CORTE DIST",
            "CORTE ENERGETICO", "CORTE CONFIABILIDADE", "CORTE EOL", "CORTE UFV",
            *[f"{fonte} MINIMO" for fonte in GENERATION_SOURCES],
            *[f"{fonte} MAXIMO" for fonte in GENERATION_SOURCES],
            "LIMITE_NE", "LIMITE_NNE",
        ]
        cols_present = [c for c in table_columns if c in filtered.columns]
        st.dataframe(filtered[cols_present], width="stretch", hide_index=True)


# =============================================================================
# FUNCAO PRINCIPAL DE VISUALIZACAO
# =============================================================================

@st.fragment
def render_visualizations() -> None:
    """Renderiza a interface de visualizacoes com abas."""
    if not output_available():
        st.warning("Arquivos de saída não encontrados. Execute o processamento primeiro.")
        return
    
    st.markdown("### Visualizações das principais saídas")
    
    viz_tabs = st.tabs([
        "Cortes Mensais",
        "Por Hora do Mês", 
        "Por Perfil de Carga",
        "Balanço",
        "Curva de Permanência Anual",
        "Curva de Permanência Mensal",
        "Simulação & What-If",
    ])
    
    with viz_tabs[0]:
        st.markdown("**Cortes mensais em MWmed por subsistema e ano**")
        page_monthly_mwmed()
    
    with viz_tabs[1]:
        st.markdown("**Corte ponderado por hora para um mês específico**")
        page_month_hour()
    
    with viz_tabs[2]:
        st.markdown("**Corte médio por hora para um perfil de carga específico**")
        page_profile()
    
    with viz_tabs[3]:
        page_balance()

    with viz_tabs[4]:
        st.markdown("**Curva de permanência anual de cortes**")
        page_permanence()
    
    with viz_tabs[5]:
        st.markdown("**Curva de permanência mensal de cortes**")
        page_permanence_monthly()

    with viz_tabs[6]:
        engine.render_simulacao_whatif_tab()
