"""
Modulo: input_preview.py
Descricao: Visualizacoes dos arquivos CSV de entrada (Carga, Geracao, Limites, MMGD).
"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st


# =============================================================================
# CONFIGURACOES
# =============================================================================

MONTHS = {
    1: "janeiro", 2: "fevereiro", 3: "março", 4: "abril",
    5: "maio", 6: "junho", 7: "julho", 8: "agosto",
    9: "setembro", 10: "outubro", 11: "novembro", 12: "dezembro",
}

MONTH_SHORT = {
    1: "jan", 2: "fev", 3: "mar", 4: "abr",
    5: "mai", 6: "jun", 7: "jul", 8: "ago",
    9: "set", 10: "out", 11: "nov", 12: "dez",
}

COLORS_LINE = ["#0066CC", "#E63946"]  # Azul para Max, Vermelho para Min


def month_label(month: int) -> str:
    return MONTHS.get(int(month), str(month))


def month_short_label(month: int) -> str:
    return MONTH_SHORT.get(int(month), str(month))


# =============================================================================
# GRAFICOS AUXILIARES
# =============================================================================

def chart_monthly_all_periods(df: pd.DataFrame, value_col: str, title: str, y_title: str) -> alt.Chart:
    """
    Grafico de barras com media mensal para TODOS os meses/ano do horizonte.
    Eixo X: ANO-MES (ex: "2026-05", "2026-06", ...)
    """
    # Agrupar por ANO e MES
    monthly = df.groupby(["ANO", "MES"], as_index=False)[value_col].mean()
    monthly = monthly.sort_values(["ANO", "MES"])
    
    # Criar label para eixo X: "ano-mes" (ex: "2026-05")
    monthly["PERIODO"] = monthly.apply(
        lambda r: f"{int(r['ANO'])}-{int(r['MES']):02d}", axis=1
    )
    monthly["PERIODO_LABEL"] = monthly.apply(
        lambda r: f"{month_short_label(r['MES'])}/{int(r['ANO'])}", axis=1
    )
    
    chart = alt.Chart(monthly).mark_bar(color="#0066CC", size=18).encode(
        x=alt.X("PERIODO:N", title="Período", sort=None, 
                axis=alt.Axis(labelAngle=-45, labelFontSize=10)),
        y=alt.Y(f"{value_col}:Q", title=y_title, axis=alt.Axis(
            grid=True, labelFontSize=11,
            labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
        )),
        tooltip=[
            alt.Tooltip("PERIODO_LABEL:N", title="Período"),
            alt.Tooltip(f"{value_col}:Q", title=y_title, format=",.2f"),
        ],
    ).properties(title=title, height=350)
    
    return chart


def chart_monthly_avg(df: pd.DataFrame, value_col: str, title: str, y_title: str) -> alt.Chart:
    """Grafico de barras com media mensal (apenas 12 meses)."""
    monthly = df.groupby("MES", as_index=False)[value_col].mean()
    monthly["MES_LABEL"] = monthly["MES"].map(month_label)
    
    chart = alt.Chart(monthly).mark_bar(color="#0066CC", size=20).encode(
        x=alt.X("MES:O", title="Mês", axis=alt.Axis(labelAngle=-45, labelFontSize=11)),
        y=alt.Y(f"{value_col}:Q", title=y_title, axis=alt.Axis(
            grid=True, labelFontSize=11,
            labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
        )),
        tooltip=[
            alt.Tooltip("MES_LABEL:N", title="Mês"),
            alt.Tooltip(f"{value_col}:Q", title=y_title, format=",.2f"),
        ],
    ).properties(title=title, height=350)
    
    return chart


def chart_hourly(df: pd.DataFrame, value_col: str, title: str, y_title: str) -> alt.Chart:
    """Grafico de linha com media horaria."""
    hourly = df.groupby("HORA", as_index=False)[value_col].mean()
    
    chart = alt.Chart(hourly).mark_line(color="#0066CC", size=2).encode(
        x=alt.X("HORA:O", title="Hora", axis=alt.Axis(labelFontSize=11)),
        y=alt.Y(f"{value_col}:Q", title=y_title, axis=alt.Axis(
            grid=True, labelFontSize=11,
            labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
        )),
        tooltip=[
            alt.Tooltip("HORA:O", title="Hora"),
            alt.Tooltip(f"{value_col}:Q", title=y_title, format=",.2f"),
        ],
    ).properties(title=title, height=350)
    
    return chart


def chart_monthly_minmax_all_periods(df: pd.DataFrame, title: str) -> alt.Chart:
    """
    Grafico de barras agrupadas para Geracao Min e Max mensal.
    Com todos os meses/ano do horizonte.
    """
    # Agrupar por ANO e MES
    monthly = df.groupby(["ANO", "MES"], as_index=False).agg({
        "Geracao_Min": "mean",
        "Geracao_Max": "mean"
    })
    monthly = monthly.sort_values(["ANO", "MES"])
    
    # Criar label para eixo X
    monthly["PERIODO"] = monthly.apply(
        lambda r: f"{int(r['ANO'])}-{int(r['MES']):02d}", axis=1
    )
    monthly["PERIODO_LABEL"] = monthly.apply(
        lambda r: f"{month_short_label(r['MES'])}/{int(r['ANO'])}", axis=1
    )
    
    # Melt para formato long
    monthly_long = monthly.melt(
        id_vars=["PERIODO", "PERIODO_LABEL"], 
        value_vars=["Geracao_Min", "Geracao_Max"],
        var_name="Tipo", 
        value_name="Valor"
    )
    monthly_long["Tipo"] = monthly_long["Tipo"].replace({
        "Geracao_Min": "Geração Mínima",
        "Geracao_Max": "Geração Máxima"
    })
    
    chart = alt.Chart(monthly_long).mark_bar(size=10).encode(
        x=alt.X("PERIODO:N", title="Período", sort=None,
                axis=alt.Axis(labelAngle=-45, labelFontSize=10)),
        y=alt.Y("Valor:Q", title="MW", axis=alt.Axis(
            grid=True, labelFontSize=11,
            labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
        )),
        color=alt.Color("Tipo:N", scale=alt.Scale(
            domain=["Geração Máxima", "Geração Mínima"],
            range=["#0066CC", "#E63946"]
        ), legend=alt.Legend(title=None, orient="top")),
        xOffset="Tipo:N",
        tooltip=[
            alt.Tooltip("PERIODO_LABEL:N", title="Período"),
            alt.Tooltip("Tipo:N", title="Tipo"),
            alt.Tooltip("Valor:Q", title="MW", format=",.2f"),
        ],
    ).properties(title=title, height=350)
    
    return chart


def chart_hourly_minmax(df: pd.DataFrame, title: str) -> alt.Chart:
    """Grafico de linhas para Geracao Min e Max por hora."""
    hourly = df.groupby("HORA", as_index=False).agg({
        "Geracao_Min": "mean",
        "Geracao_Max": "mean"
    })
    
    # Melt para formato long
    hourly_long = hourly.melt(
        id_vars=["HORA"], 
        value_vars=["Geracao_Min", "Geracao_Max"],
        var_name="Tipo", 
        value_name="Valor"
    )
    hourly_long["Tipo"] = hourly_long["Tipo"].replace({
        "Geracao_Min": "Geração Mínima",
        "Geracao_Max": "Geração Máxima"
    })
    
    chart = alt.Chart(hourly_long).mark_line(size=2).encode(
        x=alt.X("HORA:O", title="Hora", axis=alt.Axis(labelFontSize=11)),
        y=alt.Y("Valor:Q", title="MW", axis=alt.Axis(
            grid=True, labelFontSize=11,
            labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
        )),
        color=alt.Color("Tipo:N", scale=alt.Scale(
            domain=["Geração Máxima", "Geração Mínima"],
            range=["#0066CC", "#E63946"]
        ), legend=alt.Legend(title=None, orient="top")),
        tooltip=[
            alt.Tooltip("HORA:O", title="Hora"),
            alt.Tooltip("Tipo:N", title="Tipo"),
            alt.Tooltip("Valor:Q", title="MW", format=",.2f"),
        ],
    ).properties(title=title, height=350)
    
    return chart


def chart_monthly_all_periods_limites(df: pd.DataFrame, value_col: str, title: str, y_title: str) -> alt.Chart:
    """
    Grafico de barras para Limites - todos os meses/ano do horizonte.
    """
    # Agrupar por ANO e MES
    monthly = df.groupby(["ANO", "MES"], as_index=False)[value_col].mean()
    monthly = monthly.sort_values(["ANO", "MES"])
    
    # Criar label para eixo X
    monthly["PERIODO"] = monthly.apply(
        lambda r: f"{int(r['ANO'])}-{int(r['MES']):02d}", axis=1
    )
    monthly["PERIODO_LABEL"] = monthly.apply(
        lambda r: f"{month_short_label(r['MES'])}/{int(r['ANO'])}", axis=1
    )
    
    chart = alt.Chart(monthly).mark_bar(color="#0066CC", size=18).encode(
        x=alt.X("PERIODO:N", title="Período", sort=None,
                axis=alt.Axis(labelAngle=-45, labelFontSize=10)),
        y=alt.Y(f"{value_col}:Q", title=y_title, axis=alt.Axis(
            grid=True, labelFontSize=11,
            labelExpr="replace(format(datum.value, ',.0f'), ',', '.')"
        )),
        tooltip=[
            alt.Tooltip("PERIODO_LABEL:N", title="Período"),
            alt.Tooltip(f"{value_col}:Q", title=y_title, format=",.2f"),
        ],
    ).properties(title=title, height=350)
    
    return chart


# =============================================================================
# PAGINAS POR ARQUIVO
# =============================================================================

def preview_carga(df: pd.DataFrame) -> None:
    """Preview do arquivo carga.csv."""
    st.markdown("#### Carga")
    
    # Filtros
    casos = sorted(df["CASO"].dropna().unique().tolist())
    subsistemas = sorted(df["SUBSISTEMA"].dropna().unique().tolist())
    perfis = sorted(df["PERFIL"].dropna().unique().tolist())
    anos = sorted(int(v) for v in df["ANO"].dropna().unique())
    
    c1, c2, c3, c4, _ = st.columns(5)
    caso = c1.selectbox("Caso", casos, index=0, key="inp_carga_caso")
    subsistema = c2.selectbox("Subsistema", subsistemas, index=0, key="inp_carga_sub")
    perfil = c3.selectbox("Perfil", perfis, index=0, key="inp_carga_perfil")
    ano = c4.selectbox("Ano", ["Todos"] + anos, index=0, key="inp_carga_ano")
    
    # Filtrar dados
    filtered = df[
        (df["CASO"] == caso) & 
        (df["SUBSISTEMA"] == subsistema) & 
        (df["PERFIL"] == perfil)
    ].copy()
    
    if ano != "Todos":
        filtered = filtered[filtered["ANO"] == ano]
    
    if filtered.empty:
        st.info("Sem dados para os filtros selecionados.")
    else:
        # Grafico 1: Perfil Mensal de Carga (todos os meses/ano)
        chart1 = chart_monthly_all_periods(filtered, "VALOR", "Perfil Mensal de Carga", "MW")
        st.altair_chart(chart1, width="stretch")
        
        # Grafico 2: Perfil Horário de Carga
        chart2 = chart_hourly(filtered, "VALOR", "Perfil Horário de Carga", "MW")
        st.altair_chart(chart2, width="stretch")
    
    # Tabela
    with st.expander("Visualizar dados (tabela)", expanded=False):
        st.dataframe(df.head(500), width="stretch", height=300)


def preview_gerns(df: pd.DataFrame) -> None:
    """Preview do arquivo gerns.csv (Geração Não Simulada)."""
    st.markdown("#### Geração Não Simulada")
    
    # Filtros
    casos = sorted(df["CASO"].dropna().unique().tolist())
    subsistemas = sorted(df["SUBSISTEMA"].dropna().unique().tolist())
    cenarios = sorted(df["CENARIO"].dropna().astype(str).unique().tolist())
    fontes = sorted(df["FONTE"].dropna().unique().tolist())
    anos = sorted(int(v) for v in df["ANO"].dropna().unique())
    
    c1, c2, c3, c4, c5 = st.columns(5)
    caso = c1.selectbox("Caso", casos, index=0, key="inp_gerns_caso")
    subsistema = c2.selectbox("Subsistema", subsistemas, index=0, key="inp_gerns_sub")
    cenario = c3.selectbox("Cenário", cenarios, index=0, key="inp_gerns_cen")
    fonte = c4.selectbox("Fonte", fontes, index=0, key="inp_gerns_fonte")
    ano = c5.selectbox("Ano", ["Todos"] + anos, index=0, key="inp_gerns_ano")
    
    # Filtrar dados
    filtered = df[
        (df["CASO"] == caso) & 
        (df["SUBSISTEMA"] == subsistema) & 
        (df["CENARIO"].astype(str) == cenario) &
        (df["FONTE"] == fonte)
    ].copy()
    
    if ano != "Todos":
        filtered = filtered[filtered["ANO"] == ano]
    
    if filtered.empty:
        st.info("Sem dados para os filtros selecionados.")
    else:
        # Grafico 1: Geração Média Mensal (todos os meses/ano)
        chart1 = chart_monthly_minmax_all_periods(filtered, "Geração Média Mensal")
        st.altair_chart(chart1, width="stretch")
        
        # Grafico 2: Geração Média por Hora
        chart2 = chart_hourly_minmax(filtered, "Geração Média por Hora")
        st.altair_chart(chart2, width="stretch")
    
    # Tabela
    with st.expander("Visualizar dados (tabela)", expanded=False):
        st.dataframe(df.head(500), width="stretch", height=300)


def preview_gersim(df: pd.DataFrame) -> None:
    """Preview do arquivo gersim.csv (Geração Simulada)."""
    st.markdown("#### Geração Simulada")
    
    # Filtros
    casos = sorted(df["CASO"].dropna().unique().tolist())
    subsistemas = sorted(df["SUBSISTEMA"].dropna().unique().tolist())
    cenarios = sorted(df["CENARIO"].dropna().astype(str).unique().tolist())
    fontes = sorted(df["FONTE"].dropna().unique().tolist())
    anos = sorted(int(v) for v in df["ANO"].dropna().unique())
    
    c1, c2, c3, c4, c5 = st.columns(5)
    caso = c1.selectbox("Caso", casos, index=0, key="inp_gersim_caso")
    subsistema = c2.selectbox("Subsistema", subsistemas, index=0, key="inp_gersim_sub")
    cenario = c3.selectbox("Cenário", cenarios, index=0, key="inp_gersim_cen")
    fonte = c4.selectbox("Fonte", fontes, index=0, key="inp_gersim_fonte")
    ano = c5.selectbox("Ano", ["Todos"] + anos, index=0, key="inp_gersim_ano")
    
    # Filtrar dados
    filtered = df[
        (df["CASO"] == caso) & 
        (df["SUBSISTEMA"] == subsistema) & 
        (df["CENARIO"].astype(str) == cenario) &
        (df["FONTE"] == fonte)
    ].copy()
    
    if ano != "Todos":
        filtered = filtered[filtered["ANO"] == ano]
    
    if filtered.empty:
        st.info("Sem dados para os filtros selecionados.")
    else:
        # Grafico: Geração Média Mensal (todos os meses/ano)
        chart1 = chart_monthly_minmax_all_periods(filtered, "Geração Média Mensal")
        st.altair_chart(chart1, width="stretch")
    
    # Tabela
    with st.expander("Visualizar dados (tabela)", expanded=False):
        st.dataframe(df.head(500), width="stretch", height=300)


def preview_limites(df: pd.DataFrame) -> None:
    """Preview do arquivo limites.csv."""
    st.markdown("#### Limites de Intercâmbio")
    
    # Filtros
    casos = sorted(df["CASO"].dropna().unique().tolist())
    
    # Verificar se NOME_LIMITE existe
    if "NOME_LIMITE" in df.columns:
        nomes_limite = sorted(df["NOME_LIMITE"].dropna().unique().tolist())
    else:
        nomes_limite = ["(não disponível)"]
    
    c1, c2 = st.columns(2)
    caso = c1.selectbox("Caso", casos, index=0, key="inp_limites_caso")
    nome_limite = c2.selectbox("Limite Representado", nomes_limite, index=0, key="inp_limites_nome")
    
    # Filtrar por caso e nome_limite
    base_filter = (df["CASO"] == caso)
    if "NOME_LIMITE" in df.columns and nome_limite != "(não disponível)":
        base_filter = base_filter & (df["NOME_LIMITE"] == nome_limite)
    
    filtered = df[base_filter].copy()
    
    if filtered.empty:
        st.info("Sem dados para os filtros selecionados.")
    else:
        # Grafico 1: Limite Médio Mensal (todos os meses/ano do horizonte)
        chart1 = chart_monthly_all_periods_limites(filtered, "VALOR", "Limite Médio Mensal", "MW")
        st.altair_chart(chart1, width="stretch")
        
        # Grafico 2: Limite por Hora (média geral)
        chart2 = chart_hourly(filtered, "VALOR", "Limite Médio por Hora", "MW")
        st.altair_chart(chart2, width="stretch")
    
    # Tabela
    with st.expander("Visualizar dados (tabela)", expanded=False):
        st.dataframe(df.head(500), width="stretch", height=300)


def preview_mmgd(df: pd.DataFrame) -> None:
    """Preview do arquivo mmgd.csv."""
    st.markdown("#### Micro e Mini Geração Distribuída (MMGD)")
    
    # Filtros
    casos = sorted(df["CASO"].dropna().unique().tolist())
    subsistemas = sorted(df["SUBSISTEMA"].dropna().unique().tolist())
    cenarios = sorted(df["CENARIO"].dropna().astype(str).unique().tolist())
    
    c1, c2, c3 = st.columns(3)
    caso = c1.selectbox("Caso", casos, index=0, key="inp_mmgd_caso")
    subsistema = c2.selectbox("Subsistema", subsistemas, index=0, key="inp_mmgd_sub")
    cenario = c3.selectbox("Cenário", cenarios, index=0, key="inp_mmgd_cen")
    
    # Filtrar dados
    filtered = df[
        (df["CASO"] == caso) & 
        (df["SUBSISTEMA"] == subsistema) &
        (df["CENARIO"].astype(str) == cenario)
    ].copy()
    
    if filtered.empty:
        st.info("Sem dados para os filtros selecionados.")
    else:
        # Grafico 1: MMGD Média Mensal (todos os meses/ano)
        chart1 = chart_monthly_all_periods(filtered, "Geracao_Max", "MMGD Média Mensal", "MW")
        st.altair_chart(chart1, width="stretch")
        
        # Grafico 2: MMGD por Hora
        chart2 = chart_hourly(filtered, "Geracao_Max", "MMGD Média por Hora", "MW")
        st.altair_chart(chart2, width="stretch")
    
    # Tabela
    with st.expander("Visualizar dados (tabela)", expanded=False):
        st.dataframe(df.head(500), width="stretch", height=300)


# =============================================================================
# FUNCAO PRINCIPAL
# =============================================================================

def render_input_preview(uploaded_files: dict) -> None:
    """
    Renderiza a visualização dos arquivos de entrada.
    
    Args:
        uploaded_files: Dicionário com os arquivos carregados
                       {"carga": file, "gerns": file, ...}
    """
    st.markdown("### Visualização dos Arquivos de Entrada")
    
    input_tabs = st.tabs([
        "Carga",
        "Geração Não Simulada",
        "Geração Simulada",
        "Limites",
        "MMGD",
    ])
    
    with input_tabs[0]:
        if "carga" in uploaded_files:
            df = pd.read_csv(uploaded_files["carga"], low_memory=False)
            uploaded_files["carga"].seek(0)
            preview_carga(df)
        else:
            st.warning("Arquivo carga.csv não carregado.")
    
    with input_tabs[1]:
        if "gerns" in uploaded_files:
            df = pd.read_csv(uploaded_files["gerns"], low_memory=False)
            uploaded_files["gerns"].seek(0)
            preview_gerns(df)
        else:
            st.warning("Arquivo gerns.csv não carregado.")
    
    with input_tabs[2]:
        if "gersim" in uploaded_files:
            df = pd.read_csv(uploaded_files["gersim"], low_memory=False)
            uploaded_files["gersim"].seek(0)
            preview_gersim(df)
        else:
            st.warning("Arquivo gersim.csv não carregado.")
    
    with input_tabs[3]:
        if "limites" in uploaded_files:
            df = pd.read_csv(uploaded_files["limites"], low_memory=False)
            uploaded_files["limites"].seek(0)
            preview_limites(df)
        else:
            st.warning("Arquivo limites.csv não carregado.")
    
    with input_tabs[4]:
        if "mmgd" in uploaded_files:
            df = pd.read_csv(uploaded_files["mmgd"], low_memory=False)
            uploaded_files["mmgd"].seek(0)
            preview_mmgd(df)
        else:
            st.warning("Arquivo mmgd.csv não carregado.")
