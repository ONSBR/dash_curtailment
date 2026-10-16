"""
Módulo: source/engine.py
Descrição: Motor analítico e visual para a aba "Simulação & What-If" na aplicação oficial de produção:
- Leitura direta e veloz das partições mensais em output/ com cache em memória
- Estatísticas de dispersão 24h (P10-P90, Média, Mediana) e nuvem de cenários reais
- Seleção dinâmica de ponto da nuvem para simulação
- Calculadora de Cenário Hipotético (What-If) com recálculo oficial via source/main.py
- Renderização visual do bloco "Fechamento Global do Balanço Energético do SIN"
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
import textwrap
import pandas as pd
import numpy as np
import altair as alt
import plotly.graph_objects as go
import streamlit as st

# Importa o algoritmo oficial de produção
import main as curtailment_main

# Configurações de caminhos dentro de source/
SCRIPT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SCRIPT_DIR.parent / "output"

# Subsistemas físicos mapeados
SUBS_CONFIG = {
    "SE/CO": ("SUDESTE", 1),
    "SUL": ("SUL", 2),
    "NORDESTE": ("NORDESTE", 3),
    "NORTE": ("NORTE", 4),
}

# Variáveis disponíveis para análise de dispersão
VARIAVEIS_ANALISE = {
    "CORTE TOTAL": "CORTE_TOTAL",
    "CORTE ENERGETICO": "CORTE_ENERGETICO",
    "CORTE CONFIABILIDADE": "CORTE_CONFIABILIDADE",
    "CORTE DIST": "CORTE_DIST",
    "DEFICIT": "DEFICIT",
}

COLS_BALANCE = [
    "CASO", "DATA", "ANO", "MES", "HORA", "PERFIL_CARGA", "CENARIO",
    "CORTE_ENERGETICO", "CORTE_CONFIABILIDADE", "DEFICIT", "CORTE_DIST",
    "CORTE_EOL", "CORTE_UFV", "VALOR_CARGA", "CARGA"
]


# =============================================================================
# 1. Catálogo e Leitura Otimizada dos Parquets de Saída
# =============================================================================

def get_output_catalog() -> dict[str, Any]:
    """
    Descobre os subsistemas, anos e meses disponíveis na estrutura particionada de output/.
    """
    if not OUTPUT_DIR.exists():
        return {"subsistemas": [], "anos_por_sub": {}, "meses_por_sub_ano": {}}

    subsistemas = []
    anos_por_sub = {}
    meses_por_sub_ano = {}

    for sub_dir in sorted(OUTPUT_DIR.iterdir()):
        if sub_dir.is_dir() and not sub_dir.name.startswith("."):
            sub_name = sub_dir.name
            anos = []
            meses_por_ano = {}
            for ano_dir in sorted(sub_dir.iterdir()):
                if ano_dir.is_dir() and ano_dir.name.isdigit():
                    ano_val = int(ano_dir.name)
                    anos.append(ano_val)
                    meses = []
                    for mes_dir in sorted(ano_dir.iterdir()):
                        if mes_dir.is_dir() and mes_dir.name.isdigit():
                            meses.append(int(mes_dir.name))
                    meses_por_ano[ano_val] = sorted(meses)
            if anos:
                subsistemas.append(sub_name)
                anos_por_sub[sub_name] = sorted(anos)
                meses_por_sub_ano[sub_name] = meses_por_ano

    # Posiciona SIN como primeiro se disponível
    if "SIN" in subsistemas:
        subsistemas.remove("SIN")
        subsistemas.insert(0, "SIN")

    return {
        "subsistemas": subsistemas,
        "anos_por_sub": anos_por_sub,
        "meses_por_sub_ano": meses_por_sub_ano,
    }


@st.cache_data(show_spinner=False)
def load_output_monthly_balance(
    subsistema: str,
    ano: int,
    mes: int | str | None = None,
) -> pd.DataFrame:
    """
    Carrega o balanço com projeção otimizada de colunas.
    Se mes for especificado, carrega apenas o arquivo mensal (~100 KB).
    Se mes for None ou 'Todos', concatena os meses daquele ano com alta performance.
    """
    is_all = mes is None or str(mes).strip().lower() in ["todos", "all", "none", "0"]
    ano_dir = OUTPUT_DIR / subsistema / str(ano)

    if not ano_dir.exists():
        return pd.DataFrame()

    dfs = []
    if not is_all:
        p = ano_dir / f"{int(mes):02d}" / "balanco.parquet"
        if p.exists():
            try:
                df_m = pd.read_parquet(p)
                dfs.append(df_m)
            except Exception:
                pass
    else:
        for mes_dir in sorted(ano_dir.iterdir()):
            if mes_dir.is_dir() and mes_dir.name.isdigit():
                p = mes_dir / "balanco.parquet"
                if p.exists():
                    try:
                        df_m = pd.read_parquet(p)
                        dfs.append(df_m)
                    except Exception:
                        pass

    if not dfs:
        return pd.DataFrame()

    df_out = pd.concat(dfs, ignore_index=True)

    # Padronizações de colunas
    if "CORTE_TOTAL" not in df_out.columns:
        c_en = df_out["CORTE_ENERGETICO"] if "CORTE_ENERGETICO" in df_out.columns else 0.0
        c_conf = df_out["CORTE_CONFIABILIDADE"] if "CORTE_CONFIABILIDADE" in df_out.columns else 0.0
        df_out["CORTE_TOTAL"] = pd.to_numeric(c_en, errors="coerce").fillna(0.0) + pd.to_numeric(c_conf, errors="coerce").fillna(0.0)

    # Preenchimento de nulos
    for col in ["CORTE_ENERGETICO", "CORTE_CONFIABILIDADE", "DEFICIT", "CORTE_DIST", "CORTE_EOL", "CORTE_UFV"]:
        if col in df_out.columns:
            df_out[col] = pd.to_numeric(df_out[col], errors="coerce").fillna(0.0)

    return df_out


# =============================================================================
# 2. Estatísticas Empíricas e Gráfico de Envelope 24h com Nuvem de Pontos
# =============================================================================

def compute_hourly_envelope_stats(df: pd.DataFrame, var_col: str) -> pd.DataFrame:
    """
    Calcula os percentis empíricos e parâmetros centrais por hora sem classificação de anomalias.
    """
    if df.empty or var_col not in df.columns:
        return pd.DataFrame()

    stats = (
        df.groupby("HORA", observed=True, as_index=False)[var_col]
        .agg(
            p10=lambda s: float(s.quantile(0.10)),
            p90=lambda s: float(s.quantile(0.90)),
            media=lambda s: float(s.mean()),
            mediana=lambda s: float(s.median()),
            maximo=lambda s: float(s.max()),
            minimo=lambda s: float(s.min()),
        )
    )
    return stats


def chart_hourly_dispersion_envelope(
    df: pd.DataFrame,
    var_col: str,
    var_label: str,
    sub_nome: str,
    selected_point: dict | None = None,
) -> alt.Chart:
    """
    Gera o gráfico Altair de dispersão com faixa P10-P90, linha de média,
    linha de mediana, dispersão de todos os cenários e destaque do ponto selecionado.
    """
    if df.empty or var_col not in df.columns:
        return alt.Chart(pd.DataFrame()).mark_text()

    df_plot = df.copy()
    df_plot[var_col] = pd.to_numeric(df_plot[var_col], errors="coerce").fillna(0.0)

    # Estatísticas horárias
    stats = compute_hourly_envelope_stats(df_plot, var_col)

    # Camada 1: Faixa de envelope sombreada (P10 a P90)
    envelope = (
        alt.Chart(stats)
        .mark_area(opacity=0.22, color="#94a3b8", interpolate="monotone")
        .encode(
            x=alt.X(
                "HORA:Q",
                title="Hora do Dia (0h às 23h)",
                scale=alt.Scale(domain=[0, 23]),
                axis=alt.Axis(tickCount=24, grid=True),
            ),
            y=alt.Y("p10:Q", title=f"{var_label} (MW)"),
            y2=alt.Y2("p90:Q"),
            tooltip=[
                alt.Tooltip("HORA:Q", title="Hora", format="02d"),
                alt.Tooltip("p10:Q", title="Percentil 10 (MW)", format=",.1f"),
                alt.Tooltip("mediana:Q", title="Mediana (MW)", format=",.1f"),
                alt.Tooltip("media:Q", title="Média (MW)", format=",.1f"),
                alt.Tooltip("p90:Q", title="Percentil 90 (MW)", format=",.1f"),
            ],
        )
    )

    # Camada 2: Linha da Média Horária (Azul ONS)
    linha_media = (
        alt.Chart(stats)
        .mark_line(color="#0066cc", size=2.8, interpolate="monotone")
        .encode(
            x="HORA:Q",
            y=alt.Y("media:Q"),
            tooltip=[
                alt.Tooltip("HORA:Q", title="Hora", format="02d"),
                alt.Tooltip("media:Q", title="Média Horária (MW)", format=",.1f"),
            ],
        )
    )

    # Camada 3: Linha tracejada da Mediana Horária
    linha_mediana = (
        alt.Chart(stats)
        .mark_line(color="#475569", strokeDash=[4, 4], size=2.0, interpolate="monotone")
        .encode(
            x="HORA:Q",
            y=alt.Y("mediana:Q"),
            tooltip=[
                alt.Tooltip("HORA:Q", title="Hora", format="02d"),
                alt.Tooltip("mediana:Q", title="Mediana (MW)", format=",.1f"),
            ],
        )
    )

    # Camada 4: Nuvem com todos os pontos individuais (cenários-hora)
    pts = (
        alt.Chart(df_plot)
        .mark_circle(size=42, opacity=0.35, color="#64748b")
        .encode(
            x=alt.X("HORA:Q"),
            y=alt.Y(f"{var_col}:Q"),
            tooltip=[
                alt.Tooltip("DATA:N", title="Data"),
                alt.Tooltip("HORA:Q", title="Hora", format="02d"),
                alt.Tooltip("PERFIL_CARGA:N", title="Perfil de Carga"),
                alt.Tooltip("CENARIO:N", title="Cenário"),
                alt.Tooltip(f"{var_col}:Q", title=f"{var_label} (MW)", format=",.1f"),
            ],
        )
    )

    layers = [envelope, pts, linha_media, linha_mediana]

    # Camada 5: Destaque do ponto selecionado pelo usuário (se houver)
    if selected_point is not None:
        p_hora = selected_point.get("HORA")
        p_cenario = selected_point.get("CENARIO")
        p_perfil = selected_point.get("PERFIL_CARGA")

        ponto_match = df_plot[
            (df_plot["HORA"] == p_hora) &
            (df_plot["CENARIO"].astype(str) == str(p_cenario)) &
            (df_plot["PERFIL_CARGA"].astype(str) == str(p_perfil))
        ]

        if not ponto_match.empty:
            destaque_pt = (
                alt.Chart(ponto_match)
                .mark_circle(size=180, color="#f59e0b", stroke="#b45309", strokeWidth=2.8, opacity=1.0)
                .encode(
                    x="HORA:Q",
                    y=alt.Y(f"{var_col}:Q"),
                    tooltip=[
                        alt.Tooltip("DATA:N", title="⭐ PONTO SELECIONADO"),
                        alt.Tooltip("HORA:Q", title="Hora", format="02d"),
                        alt.Tooltip("PERFIL_CARGA:N", title="Perfil"),
                        alt.Tooltip("CENARIO:N", title="Cenário"),
                        alt.Tooltip(f"{var_col}:Q", title="Valor (MW)", format=",.1f"),
                    ],
                )
            )
            layers.append(destaque_pt)

    chart = (
        alt.layer(*layers)
        .properties(
            title={
                "text": f"Dispersão Horária & Envelope P10–P90: {var_label} — {sub_nome}",
                "subtitle": "Faixa Cinza: P10–P90 | Linha Azul: Média | Linha Tracejada: Mediana | Círculo Âmbar: Ponto Selecionado",
                "fontSize": 15,
                "subtitleFontSize": 12,
            },
            height=430,
        )
        .configure_axis(gridColor="#f1f5f9", titleFontSize=12, labelFontSize=11)
    )

    return chart


def chart_hourly_dispersion_envelope_plotly(
    df: pd.DataFrame,
    var_col: str,
    var_label: str,
    sub_nome: str,
    selected_point: dict | None = None,
) -> go.Figure:
    """
    Gera o gráfico Plotly de dispersão com faixa P10-P90, linha de média,
    linha de mediana, nuvem de todos os cenários reais (clicáveis) e destaque do ponto selecionado.
    """
    if df.empty or var_col not in df.columns:
        return go.Figure()

    df_plot = df.copy()
    df_plot[var_col] = pd.to_numeric(df_plot[var_col], errors="coerce").fillna(0.0)

    # Estatísticas horárias
    stats = compute_hourly_envelope_stats(df_plot, var_col)

    fig = go.Figure()

    # 1. Faixa P10 a P90 (Área sombreada)
    fig.add_trace(
        go.Scatter(
            x=stats["HORA"],
            y=stats["p10"],
            mode="lines",
            line=dict(width=0),
            showlegend=False,
            hoverinfo="skip",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=stats["HORA"],
            y=stats["p90"],
            mode="lines",
            line=dict(width=0),
            fill="tonexty",
            fillcolor="rgba(148, 163, 184, 0.28)",
            name="Envelope P10–P90 (Empírico)",
            hoverinfo="skip",
        )
    )

    # 2. Linha da Média Horária (Azul ONS)
    fig.add_trace(
        go.Scatter(
            x=stats["HORA"],
            y=stats["media"],
            mode="lines",
            line=dict(color="#0066cc", width=2.8),
            name="Média Horária",
            hovertemplate="<b>%{x:02d}h00</b><br>Média: %{y:,.1f} MW<extra></extra>",
        )
    )

    # 3. Linha da Mediana Horária (Cinza tracejado)
    fig.add_trace(
        go.Scatter(
            x=stats["HORA"],
            y=stats["mediana"],
            mode="lines",
            line=dict(color="#475569", width=2.0, dash="dash"),
            name="Mediana Horária",
            hovertemplate="<b>%{x:02d}h00</b><br>Mediana: %{y:,.1f} MW<extra></extra>",
        )
    )

    # 4. Nuvem de Pontos (Cenários-Hora Clicáveis)
    # Colunas customdata: [CENARIO, PERFIL_CARGA, DATA, HORA, VALOR]
    customdata = np.stack(
        (
            df_plot["CENARIO"].astype(str),
            df_plot["PERFIL_CARGA"].astype(str),
            df_plot["DATA"].astype(str),
            df_plot["HORA"].astype(int),
            df_plot[var_col].astype(float),
        ),
        axis=-1,
    )

    fig.add_trace(
        go.Scatter(
            x=df_plot["HORA"],
            y=df_plot[var_col],
            mode="markers",
            marker=dict(
                size=7,
                color="#64748b",
                opacity=0.45,
                line=dict(width=0.5, color="#334155"),
            ),
            name="Cenários-Hora (Clique p/ Selecionar)",
            customdata=customdata,
            hovertemplate=(
                "<b>%{customdata[2]} | %{customdata[3]:02d}h00</b><br>"
                "Perfil: %{customdata[1]}<br>"
                "Cenário: %{customdata[0]}<br>"
                f"{var_label}: %{{y:,.1f}} MW<br>"
                "<i>👉 Clique para carregar na Calculadora</i><extra></extra>"
            ),
        )
    )

    # 5. Destaque do Ponto Selecionado (se houver)
    if selected_point is not None:
        p_hora = int(selected_point.get("HORA", 12))
        p_val = float(selected_point.get(var_col, 0.0))
        p_cenario = str(selected_point.get("CENARIO", ""))
        p_perfil = str(selected_point.get("PERFIL_CARGA", ""))
        p_data = str(selected_point.get("DATA", ""))

        fig.add_trace(
            go.Scatter(
                x=[p_hora],
                y=[p_val],
                mode="markers",
                marker=dict(
                    size=16,
                    color="#f59e0b",
                    symbol="circle",
                    line=dict(width=3, color="#b45309"),
                ),
                name="⭐ Ponto Ativo",
                hovertemplate=(
                    f"<b>⭐ PONTO SELECIONADO</b><br>"
                    f"Data: {p_data} | {p_hora:02d}h00<br>"
                    f"Perfil: {p_perfil}<br>"
                    f"Cenário: {p_cenario}<br>"
                    f"Valor: {p_val:,.1f} MW<extra></extra>"
                ),
            )
        )

    # Layout elegante estilo ONS
    fig.update_layout(
        title=dict(
            text=f"Dispersão Horária & Nuvem de Cenários — {var_label} ({sub_nome})",
            font=dict(size=14, color="#002247"),
        ),
        xaxis=dict(
            title=dict(text="Hora do Dia (0h às 23h)", standoff=12),
            tickmode="linear",
            tick0=0,
            dtick=1,
            range=[-0.5, 23.5],
            gridcolor="#f1f5f9",
            zeroline=False,
        ),
        yaxis=dict(
            title=f"{var_label} (MW)",
            gridcolor="#e2e8f0",
            zeroline=True,
            zerolinecolor="#cbd5e1",
        ),
        legend=dict(
            orientation="h",
            yanchor="top",
            y=-0.32,
            xanchor="center",
            x=0.5,
            bgcolor="rgba(255, 255, 255, 0.8)",
        ),
        clickmode="event+select",
        margin=dict(l=45, r=20, t=40, b=110),
        hovermode="closest",
        height=510,
    )

    return fig


def render_point_characteristics_card(ponto: dict, var_col: str, var_label: str) -> str:
    """
    Renderiza um card com as características do ponto clicado pelo usuário no gráfico.
    """
    hora = int(ponto.get("HORA", 12))
    cenario = str(ponto.get("CENARIO", "-"))
    perfil = str(ponto.get("PERFIL_CARGA", "-"))
    data = str(ponto.get("DATA", "-"))
    val = float(ponto.get(var_col, 0.0))
    carga = float(ponto.get("VALOR_CARGA", ponto.get("CARGA", 0.0)))
    eol = float(ponto.get("EOL", 0.0))
    ufv = float(ponto.get("UFV", 0.0))
    mmgd = float(ponto.get("MMGD", 0.0))
    pch = float(ponto.get("PCH", 0.0))
    pct = float(ponto.get("PCT", 0.0))
    pch_pct = pch + pct
    uhe = float(ponto.get("UHE", 0.0))
    ute = float(ponto.get("UTE", 0.0))
    corte_tot = float(
        ponto.get("CORTE_TOTAL", 0.0)
        or ponto.get("CORTE TOTAL", 0.0)
        or (float(ponto.get("CORTE_EOL", 0.0) or 0.0) + float(ponto.get("CORTE_UFV", 0.0) or 0.0))
        or (float(ponto.get("CORTE_ENERGETICO", 0.0) or 0.0) + float(ponto.get("CORTE_CONFIABILIDADE", 0.0) or 0.0))
    )
    deficit = float(ponto.get("DEFICIT", 0.0))
    cdist = float(ponto.get("CORTE_DIST", ponto.get("CORTE DIST", 0.0)))
    lim_ne = float(ponto.get("LIMITE_NE", 0.0))
    lim_nne = float(ponto.get("LIMITE_NNE", 0.0))

    # Curtailment consolidado na interface (incluindo Corte Dist quando ativo)
    curtailment_total_real = corte_tot + cdist

    alerta_badge = ""
    if deficit > 0.01:
        alerta_badge = f"<span style='background:#dc2626; color:white; padding:3px 8px; border-radius:4px; font-weight:700; font-size:0.75rem; margin-left:8px;'>🚨 DÉFICIT {deficit:,.0f} MW</span>"
    elif cdist > 0.01:
        alerta_badge = f"<span style='background:#ea580c; color:white; padding:3px 8px; border-radius:4px; font-weight:700; font-size:0.75rem; margin-left:8px;'>⚡ CORTE DIST {cdist:,.0f} MW</span>"

    help_dist_icon = ""
    if cdist > 0.01:
        help_text = (
            f"Composição do Curtailment:&#10;"
            f"• EOL+UFV Centralizado: {corte_tot:,.1f} MW&#10;"
            f"• Corte Distribuição (MMGD): {cdist:,.1f} MW&#10;"
            f"• Total Consolidado: {curtailment_total_real:,.1f} MW&#10;&#10;"
        )
        help_dist_icon = (
            f"<span title='{help_text}' style='cursor: help; display: inline-flex; align-items: center; "
            f"justify-content: center; width: 14px; height: 14px; border-radius: 50%; background: #ea580c; "
            f"color: white; font-size: 0.65rem; font-weight: 700; line-height: 1; flex-shrink: 0; margin-left: 4px;'>?</span>"
        )
    else:
        help_text = (
            f"Curtailment centralizado nas usinas EOL e UFV ({corte_tot:,.1f} MW).&#10;"
        )
        help_dist_icon = (
            f"<span title='{help_text}' style='cursor: help; display: inline-flex; align-items: center; "
            f"justify-content: center; width: 14px; height: 14px; border-radius: 50%; background: #94a3b8; "
            f"color: white; font-size: 0.65rem; font-weight: 700; line-height: 1; flex-shrink: 0; margin-left: 4px;'>?</span>"
        )

    return f"""
<div style="background: #f8fafc; border: 1.5px solid #cbd5e1; border-radius: 10px; padding: 12px 16px; margin-top: 8px; margin-bottom: 14px; box-shadow: 0 2px 6px rgba(0,0,0,0.04);">
  <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #e2e8f0; padding-bottom: 8px; margin-bottom: 10px; flex-wrap: wrap; gap: 8px;">
    <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
      <span style="font-size: 1.15rem;">⭐</span>
      <span style="font-size: 0.94rem; font-weight: 700; color: #002247; white-space: nowrap;">
        Ponto Selecionado no Gráfico: <b>{hora:02d}h00</b>
      </span>
      <span style="background: #e2e8f0; color: #334155; padding: 2px 7px; border-radius: 4px; font-size: 0.78rem; font-weight: 600; white-space: nowrap;">Data: {data}</span>
      <span style="background: #dbeafe; color: #1e40af; padding: 2px 7px; border-radius: 4px; font-size: 0.78rem; font-weight: 600; white-space: nowrap;">Perfil: {perfil}</span>
      <span style="background: #f1f5f9; color: #475569; padding: 2px 7px; border-radius: 4px; font-size: 0.78rem; font-weight: 500; white-space: nowrap;">Cenário: {cenario}</span>
      {alerta_badge}
    </div>
    <div style="text-align: right; white-space: nowrap;">
      <span style="font-size: 0.76rem; color: #64748b; text-transform: uppercase; font-weight: 600;">{var_label}:</span>
      <span style="font-size: 1.12rem; font-weight: 800; color: #0284c7; margin-left: 6px;">{val:,.1f} MW</span>
    </div>
  </div>

  <div style="display: flex; gap: 6px; flex-wrap: wrap; font-size: 0.82rem;">
    <div style="flex: 1 1 95px; min-width: 95px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">Demanda (Carga)</div>
      <div style="font-weight: 700; color: #0f172a; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{carga:,.0f} MW</div>
    </div>
    <div style="flex: 1 1 95px; min-width: 95px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">Eólica (EOL)</div>
      <div style="font-weight: 700; color: #10863b; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{eol:,.0f} MW</div>
    </div>
    <div style="flex: 1 1 95px; min-width: 95px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">Solar (UFV)</div>
      <div style="font-weight: 700; color: #d97706; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{ufv:,.0f} MW</div>
    </div>
    <div style="flex: 1 1 95px; min-width: 95px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">PCH + PCT</div>
      <div style="font-weight: 700; color: #0891b2; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{pch_pct:,.0f} MW</div>
    </div>
    <div style="flex: 1 1 95px; min-width: 95px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">MMGD (Solar Dist.)</div>
      <div style="font-weight: 700; color: #ea580c; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{mmgd:,.0f} MW</div>
    </div>
    <div style="flex: 1 1 95px; min-width: 95px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">Hidráulica (UHE)</div>
      <div style="font-weight: 700; color: #0066cc; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{uhe:,.0f} MW</div>
    </div>
    <div style="flex: 1 1 95px; min-width: 95px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">Térmica (UTE)</div>
      <div style="font-weight: 700; color: #334155; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{ute:,.0f} MW</div>
    </div>
    <div style="flex: 1 1 110px; min-width: 110px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; display: flex; align-items: center; white-space: nowrap;">
        <span>Curtailment</span>
        {help_dist_icon}
      </div>
      <div style="font-weight: 700; color: {"#b91c1c" if curtailment_total_real > 0.1 else "#15803d"}; font-size: 0.92rem; margin-top: 2px; white-space: nowrap;">{curtailment_total_real:,.1f} MW</div>
    </div>
    <div style="flex: 1.45 1 160px; min-width: 160px; background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 8px;">
      <div style="color: #64748b; font-size: 0.69rem; font-weight: 600; text-transform: uppercase; white-space: nowrap;">Limites NE / NNE</div>
      <div style="font-weight: 600; color: #475569; font-size: 0.86rem; margin-top: 2px; white-space: nowrap;">{lim_ne:,.0f} / {lim_nne:,.0f} MW</div>
    </div>
  </div>
</div>
"""


# =============================================================================
# 3. Extração de Insumos do Ponto Selecionado & Motor What-If
# =============================================================================

def extract_subsystems_point_inputs(
    ano: int,
    mes: int,
    hora: int,
    perfil: str,
    cenario: str,
) -> tuple[pd.DataFrame, float, float]:
    """
    Extrai do balanço mensal dos 4 subsistemas (SE/CO, SUL, NORDESTE, NORTE)
    os parâmetros pontuais daquele cenário-hora para alimentar a Calculadora What-If.
    """
    rows = []
    lim_ne_val = 16200.0
    lim_nne_val = 15707.0

    for sub_nome, (pasta_sub, cod) in SUBS_CONFIG.items():
        p = OUTPUT_DIR / pasta_sub / str(ano) / f"{int(mes):02d}" / "balanco.parquet"
        if not p.exists():
            continue

        try:
            df_sub = pd.read_parquet(p)
            match = df_sub[
                (df_sub["HORA"] == hora) &
                (df_sub["PERFIL_CARGA"].astype(str) == str(perfil)) &
                (df_sub["CENARIO"].astype(str) == str(cenario))
            ]
            if match.empty:
                match = df_sub[(df_sub["HORA"] == hora) & (df_sub["PERFIL_CARGA"].astype(str) == str(perfil))]
            if match.empty:
                match = df_sub[df_sub["HORA"] == hora]

            if not match.empty:
                r = match.iloc[0]
                rows.append({
                    "CODSUBS": cod,
                    "SUBSISTEMA": sub_nome,
                    "CARGA": float(r.get("CARGA", 0.0)),
                    "UHE_MIN": float(r.get("UHE_MINIMO", 0.0)),
                    "UHE_MAX": float(r.get("UHE_MAXIMO", 0.0)),
                    "UTE_MIN": float(r.get("UTE_MINIMO", 0.0)),
                    "UTE_MAX": float(r.get("UTE_MAXIMO", 0.0)),
                    "EOL_MIN": float(r.get("EOL_MINIMO", 0.0)),
                    "EOL_MAX": float(r.get("EOL_MAXIMO", 0.0)),
                    "UFV_MIN": float(r.get("UFV_MINIMO", 0.0)),
                    "UFV_MAX": float(r.get("UFV_MAXIMO", 0.0)),
                    "MMGD": float(r.get("MMGD_MAXIMO", 0.0)),
                    "PCH": float(r.get("PCH_MAXIMO", 0.0)),
                    "PCT": float(r.get("PCT_MAXIMO", 0.0)),
                })
                lim_ne_val = float(r.get("LIMITE_NE", lim_ne_val))
                lim_nne_val = float(r.get("LIMITE_NNE", lim_nne_val))
        except Exception:
            pass

    if len(rows) < 4:
        # Tabela padrão de fallback caso algum arquivo não esteja disponível
        return pd.DataFrame([
            {"CODSUBS": 1, "SUBSISTEMA": "SE/CO", "CARGA": 50000.0, "UHE_MIN": 15000.0, "UHE_MAX": 45000.0, "UTE_MIN": 2000.0, "UTE_MAX": 8000.0, "EOL_MIN": 0.0, "EOL_MAX": 1000.0, "UFV_MIN": 0.0, "UFV_MAX": 3000.0, "MMGD": 8000.0, "PCH": 2000.0, "PCT": 3000.0},
            {"CODSUBS": 2, "SUBSISTEMA": "SUL", "CARGA": 15000.0, "UHE_MIN": 4000.0, "UHE_MAX": 15000.0, "UTE_MIN": 1000.0, "UTE_MAX": 3000.0, "EOL_MIN": 0.0, "EOL_MAX": 3000.0, "UFV_MIN": 0.0, "UFV_MAX": 500.0, "MMGD": 3000.0, "PCH": 1000.0, "PCT": 500.0},
            {"CODSUBS": 3, "SUBSISTEMA": "NORDESTE", "CARGA": 15000.0, "UHE_MIN": 3000.0, "UHE_MAX": 12000.0, "UTE_MIN": 500.0, "UTE_MAX": 2000.0, "EOL_MIN": 0.0, "EOL_MAX": 18000.0, "UFV_MIN": 0.0, "UFV_MAX": 9000.0, "MMGD": 4000.0, "PCH": 200.0, "PCT": 400.0},
            {"CODSUBS": 4, "SUBSISTEMA": "NORTE", "CARGA": 10000.0, "UHE_MIN": 5000.0, "UHE_MAX": 18000.0, "UTE_MIN": 500.0, "UTE_MAX": 2000.0, "EOL_MIN": 0.0, "EOL_MAX": 0.0, "UFV_MIN": 0.0, "UFV_MAX": 500.0, "MMGD": 1000.0, "PCH": 300.0, "PCT": 200.0},
        ]), lim_ne_val, lim_nne_val

    return pd.DataFrame(rows), lim_ne_val, lim_nne_val


def execute_whatif_dispatch(
    df_table: pd.DataFrame,
    limite_ne: float,
    limite_nne: float,
    ano: int = 2026,
    mes: int = 9,
    hora: int = 12,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Executa o motor oficial de cálculo de Curtailment para os valores customizados da calculadora.
    Retorna (df_final, df_bal, df_corte).
    """
    caso = 1
    data = f"{ano:04d}-{mes:02d}-01"
    perfil = "WhatIf_Custom"
    cenario = "CENARIO_WHATIF"

    ger_records = []
    carga_records = []

    for _, row in df_table.iterrows():
        cod = int(row["CODSUBS"])
        sub = str(row["SUBSISTEMA"])
        carga_val = float(row["CARGA"])

        carga_records.append({
            "CASO": caso,
            "DATA": data,
            "ANO": ano,
            "MES": mes,
            "HORA": hora,
            "SUBSISTEMA": sub,
            "CODSUBS": cod,
            "PERFIL": perfil,
            "OCORRENCIA_CENARIO": 1,
            "VALOR": carga_val,
            "PATAMAR": "CUST",
        })

        fontes_map = [
            ("UHE", float(row["UHE_MIN"]), float(row["UHE_MAX"])),
            ("UTE", float(row["UTE_MIN"]), float(row["UTE_MAX"])),
            ("EOL", float(row.get("EOL_MIN", 0.0) or 0.0), float(row["EOL_MAX"])),
            ("UFV", float(row.get("UFV_MIN", 0.0) or 0.0), float(row["UFV_MAX"])),
            ("MMGD", float(row["MMGD"]), float(row["MMGD"])),
            ("PCH", float(row["PCH"]), float(row["PCH"])),
            ("PCT", float(row["PCT"]), float(row["PCT"])),
        ]

        for f_name, gmin, gmax in fontes_map:
            ger_records.append({
                "CASO": caso,
                "DATA": data,
                "ANO": ano,
                "MES": mes,
                "HORA": hora,
                "SUBSISTEMA": sub,
                "CODSUBS": cod,
                "CENARIO": cenario,
                "FONTE": f_name,
                "Geracao_Min": gmin,
                "Geracao_Max": gmax,
                "PERFIL_CARGA": perfil,
                "VALOR_CARGA": carga_val,
                "LIMITE_NNE": float(limite_nne),
                "LIMITE_NE": float(limite_ne),
            })

    # Totalização do SIN (CODSUBS 99)
    tot_carga_sin = float(df_table["CARGA"].sum())
    carga_records.append({
        "CASO": caso,
        "DATA": data,
        "ANO": ano,
        "MES": mes,
        "HORA": hora,
        "SUBSISTEMA": "SIN",
        "CODSUBS": 99,
        "PERFIL": perfil,
        "OCORRENCIA_CENARIO": 1,
        "VALOR": tot_carga_sin,
        "PATAMAR": "CUST",
    })

    for f_name in ["UHE", "UTE", "EOL", "UFV", "MMGD", "PCH", "PCT"]:
        sub_f = [r for r in ger_records if r["FONTE"] == f_name and r["CODSUBS"] != 99]
        tot_min = sum(r["Geracao_Min"] for r in sub_f)
        tot_max = sum(r["Geracao_Max"] for r in sub_f)
        ger_records.append({
            "CASO": caso,
            "DATA": data,
            "ANO": ano,
            "MES": mes,
            "HORA": hora,
            "SUBSISTEMA": "SIN",
            "CODSUBS": 99,
            "CENARIO": cenario,
            "FONTE": f_name,
            "Geracao_Min": tot_min,
            "Geracao_Max": tot_max,
            "PERFIL_CARGA": perfil,
            "VALOR_CARGA": tot_carga_sin,
            "LIMITE_NNE": float(limite_nne),
            "LIMITE_NE": float(limite_ne),
        })

    df_ger_custom = pd.DataFrame(ger_records)
    carga_custom = pd.DataFrame(carga_records)

    # Execução encadeada do pipeline oficial
    df_base = curtailment_main.gera_base_aberta(df_ger_custom.copy())
    df_bal = curtailment_main.calcula_balanco(df_base)
    df_corte = curtailment_main.categoriza_corte(df_bal)
    df_com_corte = curtailment_main.aplica_corte(df_base, df_corte)
    df_recalc = curtailment_main.recalcula_balanco(df_com_corte)
    df_uhe = curtailment_main.distribui_UHE(df_recalc)
    df_ute = curtailment_main.distribui_UTE(df_uhe)
    df_agrup = curtailment_main.gera_base_com_corte(df_ute, carga_custom)
    df_final = curtailment_main.realoca_geracoes(df_agrup)
    curtailment_main._downcast_float64_cols(df_final)

    return df_final, df_bal, df_corte


# =============================================================================
# 4. Renderização do Bloco "Fechamento Global do Balanço Energético do SIN"
# =============================================================================

def render_sin_national_balance_html(df_final: pd.DataFrame, df_bal: pd.DataFrame) -> str:
    """
    Gera exclusivamente o bloco consolidado do SIN solicitado pelo usuário:
    'Fechamento Global do Balanço Energético do SIN (Total Nacional)'.
    """
    df_sin = df_final[df_final["CODSUBS"] == 99]
    if df_sin.empty:
        return ""

    r_sin = df_sin.iloc[0]

    # Grandezas fundamentais do SIN
    carga_sin = float(r_sin.get("VALOR_CARGA", r_sin.get("CARGA", 0.0)))
    all_sources = ["EOL", "UFV", "MMGD", "UHE", "UTE", "PCH", "PCT"]
    gen_sin = sum(float(r_sin.get(s, 0.0) or 0.0) for s in all_sources)
    corte_sin = float(r_sin.get("CORTE TOTAL", 0.0) or r_sin.get("CORTE_TOTAL", 0.0))
    deficit_sin = float(r_sin.get("DEFICIT", 0.0) or 0.0)
    corte_dist = float(r_sin.get("CORTE DIST", 0.0) or r_sin.get("CORTE_DIST", 0.0))

    # Tabela consolidada por fonte
    sin_main_sources = [
        ("UHE", "Hidráulica (UHE)", "#0066cc"),
        ("UTE", "Térmica (UTE)", "#334155"),
        ("EOL", "Eólica (EOL)", "#10863b"),
        ("UFV", "Solar Centralizada (UFV)", "#d97706"),
    ]
    sin_rows_html = []
    tot_min_sin = 0.0
    tot_min_sin_with_renewables = 0.0
    tot_desp_sin = 0.0
    tot_max_sin = 0.0
    tot_corte_sin = 0.0

    for f_code, f_label, f_color in sin_main_sources:
        min_v = float(r_sin.get(f_code + "_MIN", 0.0) or 0.0)
        max_v = float(r_sin.get(f_code + "_MAX", 0.0) or 0.0)
        desp_v = float(r_sin.get(f_code, 0.0) or 0.0)
        corte_f = max_v - desp_v if (f_code in ["EOL", "UFV"] and max_v > desp_v + 0.1) else 0.0
        part_carga = (desp_v / carga_sin * 100) if carga_sin > 0 else 0.0

        tot_min_sin += min_v
        tot_desp_sin += desp_v
        tot_max_sin += max_v
        tot_corte_sin += corte_f

        if f_code in ["EOL", "UFV"]:
            tot_min_sin_with_renewables += max_v
            if min_v > 0.01:
                min_cell_sin = f"{min_v:,.0f} MW <span style='color:#64748b; font-size:0.78rem;'>({max_v:,.0f} MW)</span>"
            else:
                min_cell_sin = f"0 <span style='color:#64748b; font-size:0.78rem;'>({max_v:,.0f} MW)</span>"
        else:
            tot_min_sin_with_renewables += min_v
            min_cell_sin = f"{min_v:,.0f} MW"

        corte_badge = (
            f"<span style='color: #b91c1c; font-weight: bold;'>{corte_f:,.0f} MW</span>"
            if corte_f > 0.1 else "<span style='color: #64748b;'>0 MW</span>"
        )

        sin_rows_html.append(f"""<tr style='border-bottom: 1px solid #e2e8f0;'>
<td style='padding: 6px 8px; font-weight: 600; color: #1e293b;'>
<span style='display:inline-block; width:9px; height:9px; border-radius:50%; background:{f_color}; margin-right:6px;'></span>{f_label}
</td>
<td style='padding: 6px 8px; text-align: center; color: #475569;'>{min_cell_sin}</td>
<td style='padding: 6px 8px; text-align: center; font-weight: bold; color: #0f172a;'>{desp_v:,.0f} MW</td>
<td style='padding: 6px 8px; text-align: center; color: #64748b;'>{max_v:,.0f} MW</td>
<td style='padding: 6px 8px; text-align: center;'>{corte_badge}</td>
<td style='padding: 6px 8px; text-align: center; font-weight: 600; color: #0369a1; white-space: nowrap;'>{part_carga:.1f}%</td>
</tr>""")

    # Linha Não Despacháveis
    inflex_min_sin = sum(float(r_sin.get(f + "_MIN", 0.0) or 0.0) for f in ["MMGD", "PCH", "PCT"])
    inflex_desp_sin = sum(float(r_sin.get(f, 0.0) or 0.0) for f in ["MMGD", "PCH", "PCT"])
    inflex_max_sin = sum(float(r_sin.get(f + "_MAX", 0.0) or 0.0) for f in ["MMGD", "PCH", "PCT"])
    part_inflex = (inflex_desp_sin / carga_sin * 100) if carga_sin > 0 else 0.0

    tot_min_sin += inflex_min_sin
    tot_min_sin_with_renewables += inflex_min_sin
    tot_desp_sin += inflex_desp_sin
    tot_max_sin += inflex_max_sin

    corte_inflex_cell = (
        f"<span style='color: #ea580c; font-weight: bold;'>{corte_dist:,.0f} MW <span style='font-size:0.72rem;'>(CORTE DIST)</span></span>"
        if corte_dist > 0.01 else "<span style='color:#64748b;'>0 MW</span>"
    )

    sin_rows_html.append(f"""<tr style='border-bottom: 1.5px solid #cbd5e1; background: #f8fafc;'>
<td style='padding: 6px 8px; font-weight: 600; color: #334155;'>
<span style='display:inline-block; width:9px; height:9px; border-radius:50%; background:#94a3b8; margin-right:6px;'></span>Não Controlável <span style='font-size:0.75rem; color:#64748b;'>(MMGD + PCH + PCT)</span>
</td>
<td style='padding: 6px 8px; text-align: center; color: #64748b;'>{inflex_min_sin:,.0f} MW</td>
<td style='padding: 6px 8px; text-align: center; font-weight: bold; color: #0f172a;'>{inflex_desp_sin:,.0f} MW</td>
<td style='padding: 6px 8px; text-align: center; color: #64748b;'>{inflex_max_sin:,.0f} MW</td>
<td style='padding: 6px 8px; text-align: center;'>{corte_inflex_cell}</td>
<td style='padding: 6px 8px; text-align: center; font-weight: 600; color: #0369a1; white-space: nowrap;'>{part_inflex:.1f}%</td>
</tr>""")

    tot_min_sin_display = f"{tot_min_sin:,.0f} MW <span style='color:#475569; font-size:0.78rem; font-weight:normal;'>({tot_min_sin_with_renewables:,.0f} MW)</span>"

    corte_cell_title = f"Centralizado (EOL+UFV): {tot_corte_sin:,.1f} MW | Distribuição (MMGD): {corte_dist:,.1f} MW" if corte_dist > 0.01 else f"Centralizado (EOL+UFV): {tot_corte_sin:,.1f} MW"
    sin_rows_html.append(f"""<tr style='background: #f1f5f9; font-weight: bold;'>
<td style='padding: 8px 8px; color: #002247;'>TOTAL CONSOLIDADO DO SIN</td>
<td style='padding: 8px 8px; text-align: center; color: #002247;'>{tot_min_sin_display}</td>
<td style='padding: 8px 8px; text-align: center; color: #002247; font-size: 0.95rem;'>{tot_desp_sin:,.0f} MW</td>
<td style='padding: 8px 8px; text-align: center; color: #475569;'>{tot_max_sin:,.0f} MW</td>
<td style='padding: 8px 8px; text-align: center; color: {"#b91c1c" if (tot_corte_sin + corte_dist) > 0.1 else "#15803d"};' title='{corte_cell_title}'>{(tot_corte_sin + corte_dist):,.0f} MW</td>
<td style='padding: 8px 8px; text-align: center; color: #0369a1; white-space: nowrap;'>100.0%</td>
</tr>""")

    # Banners de alerta se houver déficit ou corte dist
    if deficit_sin > 0.01:
        banner_alerta_sin = f"""
<div style="background: rgba(220, 38, 38, 0.22); border: 1.5px solid #dc2626; border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;">
  <div style="display: flex; align-items: center; gap: 8px;">
    <span style="font-size: 1.15rem;">🚨</span>
    <span style="font-size: 0.86rem; font-weight: 700; color: #fca5a5;">
      ALERTA: DÉFICIT DE SUPRIMENTO NO SIN ({deficit_sin:,.1f} MW)
    </span>
    <span style="font-size: 0.78rem; color: #fee2e2; opacity: 0.95;">
      — Capacidade total de geração insuficiente para atender a demanda nacional horária.
    </span>
  </div>
  <span style="background: #dc2626; color: #ffffff; padding: 3px 10px; border-radius: 6px; font-weight: 800; font-size: 0.78rem; white-space: nowrap;">
    DÉFICIT: {deficit_sin:,.0f} MW
  </span>
</div>
"""
        kpi_extremo = f"""
<div style="flex: 1; min-width: 130px; background: rgba(220, 38, 38, 0.22); border: 1.5px solid #dc2626; border-radius: 8px; padding: 12px 10px;">
<div style="font-size: 0.74rem; text-transform: uppercase; color: #fca5a5; font-weight: 700;">Déficit Suprimento</div>
<div style="font-size: 1.25rem; font-weight: bold; margin-top: 2px; color: #f87171;">{deficit_sin:,.0f} MW</div>
</div>
"""
    elif corte_dist > 0.01:
        banner_alerta_sin = f"""
<div style="background: rgba(234, 88, 12, 0.22); border: 1.5px solid #ea580c; border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;">
  <div style="display: flex; align-items: center; gap: 8px;">
    <span style="font-size: 1.15rem;">⚡</span>
    <span style="font-size: 0.86rem; font-weight: 700; color: #fed7aa;">
      ALERTA: CORTE DISTRIBUIÇÃO ATIVO ({corte_dist:,.1f} MW)
    </span>
    <span style="font-size: 0.78rem; color: #ffedd5; opacity: 0.95;">
      — Usinas eólicas e solares centralizadas atingiram seus pisos mínimos de geração. Excedente alocado na distribuição.
    </span>
  </div>
  <span style="background: #ea580c; color: #ffffff; padding: 3px 10px; border-radius: 6px; font-weight: 800; font-size: 0.78rem; white-space: nowrap;">
    CORTE DIST: {corte_dist:,.0f} MW
  </span>
</div>
"""
        kpi_extremo = f"""
<div style="flex: 1; min-width: 130px; background: rgba(234, 88, 12, 0.22); border: 1.5px solid #ea580c; border-radius: 8px; padding: 12px 10px;">
<div style="font-size: 0.74rem; text-transform: uppercase; color: #fed7aa; font-weight: 700;">Corte Distribuição</div>
<div style="font-size: 1.25rem; font-weight: bold; margin-top: 2px; color: #fb923c;">{corte_dist:,.0f} MW</div>
</div>
"""
    else:
        banner_alerta_sin = ""
        kpi_extremo = """
<div style="flex: 1; min-width: 130px; background: rgba(255,255,255,0.08); border-radius: 8px; padding: 12px 10px;">
<div style="font-size: 0.74rem; text-transform: uppercase; opacity: 0.8;">Déficit / Corte Dist</div>
<div style="font-size: 1.25rem; font-weight: bold; margin-top: 2px; color: #4ade80;">0 MW</div>
</div>
"""

    raw_html = f"""<div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
<div style="background: linear-gradient(135deg, #001f3f 0%, #002e5b 100%); border-radius: 12px; padding: 22px; color: white; margin-top: 10px; margin-bottom: 20px; box-shadow: 0 4px 14px rgba(0,34,71,0.22);">

<div style="border-bottom: 1px solid rgba(255,255,255,0.2); padding-bottom: 12px; margin-bottom: 16px;">
<div style="font-size: 1.22rem; font-weight: 700;">
Fechamento Global do Balanço Energético do SIN
</div>
</div>

{banner_alerta_sin}

<div style="display: flex; justify-content: space-around; gap: 14px; margin-bottom: 16px; text-align: center; flex-wrap: wrap;">
<div style="flex: 1; min-width: 130px; background: rgba(255,255,255,0.08); border-radius: 8px; padding: 12px 10px;">
<div style="font-size: 0.74rem; text-transform: uppercase; opacity: 0.8;">Demanda Total SIN</div>
<div style="font-size: 1.25rem; font-weight: bold; margin-top: 2px;">{carga_sin:,.0f} MW</div>
</div>
<div style="flex: 1; min-width: 130px; background: rgba(255,255,255,0.08); border-radius: 8px; padding: 12px 10px;">
<div style="font-size: 0.74rem; text-transform: uppercase; opacity: 0.8;">Geração Despachada</div>
<div style="font-size: 1.25rem; font-weight: bold; margin-top: 2px;">{gen_sin:,.0f} MW</div>
</div>
<div style="flex: 1; min-width: 130px; background: rgba(255,255,255,0.08); border-radius: 8px; padding: 12px 10px;">
<div style="font-size: 0.74rem; text-transform: uppercase; opacity: 0.8;">Saldo Líquido SIN</div>
<div style="font-size: 1.25rem; font-weight: bold; margin-top: 2px; color: #4ade80;">{gen_sin - carga_sin:+,.1f} MW</div>
</div>
<div style="flex: 1; min-width: 130px; background: rgba(255,255,255,0.08); border-radius: 8px; padding: 12px 10px;">
<div style="font-size: 0.74rem; text-transform: uppercase; opacity: 0.8;">Corte EOL+UFV (Centralizado)</div>
<div style="font-size: 1.25rem; font-weight: bold; margin-top: 2px; color: {'#f87171' if corte_sin > 0.1 else '#4ade80'};">{corte_sin:,.0f} MW</div>
</div>
{kpi_extremo}
</div>

<div style="background: white; border-radius: 8px; padding: 14px; color: #1e293b;">
<div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
<div style="font-size: 0.85rem; font-weight: 700; color: #002247; text-transform: uppercase;">
Consolidação da Matriz de Geração e Despacho no SIN
</div>
<div style="font-size: 0.75rem; color: #64748b;">
* Valores entre ( ) no mínimo representam a disponibilidade integral das renováveis
</div>
</div>
<table style="width: 100%; border-collapse: collapse; font-size: 0.82rem;">
<thead>
<tr style="border-bottom: 2px solid #cbd5e1; color: #475569; font-size: 0.76rem; text-transform: uppercase;">
<th style="text-align: left; padding: 6px 8px; width: 30%;">Fonte de Geração</th>
<th style="text-align: center; padding: 6px 8px; width: 14%; white-space: nowrap;">Mínimo (MW)</th>
<th style="text-align: center; padding: 6px 8px; width: 14%; white-space: nowrap;">Despacho (MW)</th>
<th style="text-align: center; padding: 6px 8px; width: 14%; white-space: nowrap;">Máximo (MW)</th>
<th style="text-align: center; padding: 6px 8px; width: 14%; white-space: nowrap;">Curtailment</th>
<th style="text-align: center; padding: 6px 8px; width: 14%; white-space: nowrap;">Demanda (%)</th>
</tr>
</thead>
<tbody>
{''.join(sin_rows_html)}
</tbody>
</table>
</div>

</div>
</div>"""
    return textwrap.dedent(raw_html).strip()


# =============================================================================
# 5. Renderização Principal da Aba "Simulação & What-If"
# =============================================================================

def render_simulacao_whatif_tab() -> None:
    """
    Renderiza o conteúdo completo da aba 'Simulação & What-If':
    1. Filtros de Escopo (Subsistema, Ano, Mês, Variável, Perfil)
    2. Estatísticas e Gráfico de Envelope 24h & Nuvem de Cenários Reais
    3. Seleção de Ponto para Simulação
    4. Calculadora What-If e Bloco de Fechamento Global do SIN
    """
    cat_out = get_output_catalog()
    if not cat_out["subsistemas"]:
        st.warning("⚠️ Nenhum arquivo de saída particionado foi encontrado em `output/`.")
        return

    # 1. Filtros de Escopo
    c_sub, c_ano, c_mes, c_var, c_perfil = st.columns(5)

    with c_sub:
        sub_sel = st.selectbox(
            "Subsistema",
            cat_out["subsistemas"],
            index=0,
            key="whatif_tab_sub_sel",
        )

    with c_ano:
        anos_disp = cat_out["anos_por_sub"].get(sub_sel, [])
        ano_sel = st.selectbox(
            "Ano",
            anos_disp,
            index=0 if anos_disp else 0,
            key="whatif_tab_ano_sel",
        )

    with c_mes:
        meses_disp = [int(m) for m in cat_out["meses_por_sub_ano"].get(sub_sel, {}).get(ano_sel, [])]
        mes_sel = st.selectbox(
            "Mês",
            meses_disp,
            index=0 if meses_disp else 0,
            format_func=lambda m: f"Mês {int(m):02d}",
            key="whatif_tab_mes_sel",
        )

    with c_var:
        var_label_sel = st.selectbox(
            "Variável em Análise",
            list(VARIAVEIS_ANALISE.keys()),
            index=0,
            key="whatif_tab_var_sel",
        )
        var_col_sel = VARIAVEIS_ANALISE[var_label_sel]

    # Carrega dados com cache (mês único garantido)
    mes_param = int(mes_sel) if meses_disp else 9
    df_raw = load_output_monthly_balance(sub_sel, ano_sel, mes_param)

    if df_raw.empty:
        st.info("Nenhum dado encontrado para os filtros selecionados.")
        return

    perfis_disp = sorted(df_raw["PERFIL_CARGA"].dropna().astype(str).unique().tolist())
    with c_perfil:
        perfil_sel = st.selectbox(
            "Perfil de Carga",
            perfis_disp,
            index=0 if perfis_disp else 0,
            key="whatif_tab_perfil_sel",
        )

    df_filtered = df_raw[df_raw["PERFIL_CARGA"].astype(str) == str(perfil_sel)].copy()

    if df_filtered.empty:
        st.info("Nenhum dado para o perfil selecionado.")
        return

    # 2. Resolução do Ponto Ativo (Nuvem Clicável)
    df_sorted = df_filtered.sort_values(var_col_sel, ascending=False).reset_index(drop=True)
    default_point = df_sorted.iloc[0].to_dict()

    # Verifica se houve clique no gráfico registrado pelo widget Plotly
    chart_state = st.session_state.get("whatif_dispersion_chart_plotly")
    ponto_ativo = None

    if chart_state and isinstance(chart_state, dict):
        sel = chart_state.get("selection", {})
        pts = sel.get("points", [])
        if pts:
            pt_info = pts[0]
            cd = pt_info.get("customdata")
            if cd and len(cd) >= 4:
                c_cenario = str(cd[0])
                c_perfil = str(cd[1])
                c_hora = int(cd[3])
                m = df_filtered[
                    (df_filtered["HORA"] == c_hora) &
                    (df_filtered["CENARIO"].astype(str) == c_cenario) &
                    (df_filtered["PERFIL_CARGA"].astype(str) == c_perfil)
                ]
                if not m.empty:
                    ponto_ativo = m.iloc[0].to_dict()
                    st.session_state["whatif_selected_point"] = ponto_ativo

    if ponto_ativo is None:
        prev_ponto = st.session_state.get("whatif_selected_point")
        if (
            prev_ponto is not None
            and int(prev_ponto.get("ANO", -1)) == ano_sel
            and int(prev_ponto.get("MES", -1)) == mes_param
        ):
            if str(prev_ponto.get("PERFIL_CARGA")) == str(perfil_sel):
                ponto_ativo = prev_ponto
        if ponto_ativo is None:
            ponto_ativo = default_point
            st.session_state["whatif_selected_point"] = ponto_ativo

    st.markdown("#### 📈 Dispersão Horária & Nuvem de Cenários")
    st.caption(
        "🖱️ **Interatividade direta:** Clique com o mouse em qualquer ponto da nuvem abaixo para visualizar suas características operativas e transferi-lo instantaneamente para a Calculadora What-If."
    )

    # Gráfico Plotly Interativo com Envelope e Seleção por Clique
    fig = chart_hourly_dispersion_envelope_plotly(
        df=df_filtered,
        var_col=var_col_sel,
        var_label=var_label_sel,
        sub_nome=sub_sel,
        selected_point=ponto_ativo,
    )
    st.plotly_chart(
        fig,
        width="stretch",
        on_select="rerun",
        selection_mode="points",
        key="whatif_dispersion_chart_plotly",
    )

    # Card com características do ponto selecionado
    card_html = render_point_characteristics_card(
        ponto=ponto_ativo,
        var_col=var_col_sel,
        var_label=var_label_sel,
    )
    st.html(card_html)

    st.markdown("<hr style='margin: 1.2rem 0;'>", unsafe_allow_html=True)

    # 3. Calculadora What-If
    st.markdown("### 🧮 Calculadora de Cenário Hipotético (What-If)")
    st.markdown(
        "Edite a demanda e capacidades dos subsistemas ou os limites de transmissão abaixo. "
        "A simulação reexecuta o motor oficial e apresenta os novos fluxos de balanço nacional."
    )

    pt_ano = int(ponto_ativo.get("ANO", ano_sel))
    pt_mes = int(ponto_ativo.get("MES", mes_param))
    pt_hora = int(ponto_ativo.get("HORA", 12))
    pt_perfil = str(ponto_ativo.get("PERFIL_CARGA", "Alta"))
    pt_cenario = str(ponto_ativo.get("CENARIO", "1"))

    current_point_key = f"{pt_ano}_{pt_mes}_{pt_hora}_{pt_perfil}_{pt_cenario}"

    if "whatif_version" not in st.session_state:
        st.session_state["whatif_version"] = 0

    if st.session_state.get("whatif_point_key") != current_point_key:
        df_init, lim_ne_init, lim_nne_init = extract_subsystems_point_inputs(
            ano=pt_ano,
            mes=pt_mes,
            hora=pt_hora,
            perfil=pt_perfil,
            cenario=pt_cenario,
        )
        st.session_state["whatif_df_inputs"] = df_init
        st.session_state["whatif_lim_ne"] = float(lim_ne_init)
        st.session_state["whatif_lim_nne"] = float(lim_nne_init)
        st.session_state["whatif_point_key"] = current_point_key
        st.session_state["whatif_result"] = None
        st.session_state["whatif_version"] += 1

    # Botão para restaurar valores do ponto
    col_reset, col_note = st.columns([1.5, 3.5])
    with col_reset:
        if st.button("🔄 Restaurar Parâmetros do Ponto", width="stretch", help="Restaura os valores originais do ponto selecionado na nuvem."):
            df_init, lim_ne_init, lim_nne_init = extract_subsystems_point_inputs(
                ano=pt_ano,
                mes=pt_mes,
                hora=pt_hora,
                perfil=pt_perfil,
                cenario=pt_cenario,
            )
            st.session_state["whatif_df_inputs"] = df_init
            st.session_state["whatif_lim_ne"] = float(lim_ne_init)
            st.session_state["whatif_lim_nne"] = float(lim_nne_init)
            st.session_state["whatif_result"] = None
            st.session_state["whatif_version"] += 1
            st.rerun()

    with col_note:
        st.caption(f"📌 Dados pré-preenchidos a partir de: **{pt_ano} / Mês {pt_mes:02d} / {pt_hora:02d}h00 / Perfil {pt_perfil}**")

    # Editor de dados por subsistema
    st.markdown("##### 1. Demanda e Fontes de Geração por Subsistema (MW)")
    column_config = {
        "SUBSISTEMA": st.column_config.TextColumn("Subsistema", disabled=True, width="small"),
        "CODSUBS": st.column_config.NumberColumn("Cód", disabled=True, width="small"),
        "CARGA": st.column_config.NumberColumn("Carga (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "UHE_MIN": st.column_config.NumberColumn("UHE Mín (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "UHE_MAX": st.column_config.NumberColumn("UHE Máx (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "UTE_MIN": st.column_config.NumberColumn("UTE Mín (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "UTE_MAX": st.column_config.NumberColumn("UTE Máx (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "EOL_MIN": st.column_config.NumberColumn("EOL Mín (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "EOL_MAX": st.column_config.NumberColumn("EOL Máx (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "UFV_MIN": st.column_config.NumberColumn("UFV Mín (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "UFV_MAX": st.column_config.NumberColumn("UFV Máx (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "MMGD": st.column_config.NumberColumn("MMGD (MW)", min_value=0.0, step=50.0, format="%.1f"),
        "PCH": st.column_config.NumberColumn("PCH (MW)", min_value=0.0, step=10.0, format="%.1f"),
        "PCT": st.column_config.NumberColumn("PCT (MW)", min_value=0.0, step=10.0, format="%.1f"),
    }

    editor_key = f"whatif_table_editor_{st.session_state['whatif_version']}"
    edited_df = st.data_editor(
        st.session_state["whatif_df_inputs"],
        column_config=column_config,
        hide_index=True,
        width="stretch",
        key=editor_key,
    )

    # Limites de transmissão
    st.markdown("##### 2. Limites de Intercâmbio Elétrico (Transmissão)")
    cl1, cl2 = st.columns(2)
    with cl1:
        lim_ne_input = st.number_input(
            "Capacidade de Exportação do Nordeste — LIMITE_NE (MW)",
            value=float(st.session_state["whatif_lim_ne"]),
            min_value=0.0,
            step=100.0,
            key=f"whatif_lim_ne_{st.session_state['whatif_version']}",
        )
    with cl2:
        lim_nne_input = st.number_input(
            "Capacidade de Exportação Conjunta N+NE — LIMITE_NNE (MW)",
            value=float(st.session_state["whatif_lim_nne"]),
            min_value=0.0,
            step=100.0,
            key=f"whatif_lim_nne_{st.session_state['whatif_version']}",
        )

    # Botão de Execução
    st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
    if st.button("⚡ Executar Simulação do Cenário Hipotético", type="primary"):
        with st.spinner("Executando cálculo do balanço e despacho com o motor oficial..."):
            df_fin, df_b, df_c = execute_whatif_dispatch(
                df_table=edited_df,
                limite_ne=lim_ne_input,
                limite_nne=lim_nne_input,
                ano=pt_ano,
                mes=pt_mes,
                hora=pt_hora,
            )
            st.session_state["whatif_result"] = {
                "df_final": df_fin,
                "df_bal": df_b,
                "df_corte": df_c,
            }
            st.session_state["whatif_df_inputs"] = edited_df
            st.session_state["whatif_lim_ne"] = lim_ne_input
            st.session_state["whatif_lim_nne"] = lim_nne_input

    # Exibição dos resultados calculados
    res = st.session_state.get("whatif_result")
    if res is not None:
        df_final_res = res["df_final"]
        df_bal_res = res["df_bal"]
        df_corte_res = res["df_corte"]

        # Métricas de cabeçalho obtidas a partir de df_sin_res (saída pós-aplicação de cortes do main.py)
        df_sin_res = df_final_res[df_final_res["CODSUBS"] == 99]
        bal_sin_val = float(df_bal_res[df_bal_res["CODSUBS"] == 99]["BALANCO_ENERGETICO_SIN"].iloc[0]) if not df_bal_res.empty else 0.0

        corte_en_val = float(df_sin_res["CORTE ENERGETICO"].iloc[0]) if not df_sin_res.empty and "CORTE ENERGETICO" in df_sin_res.columns else 0.0
        corte_conf_val = float(df_sin_res["CORTE CONFIABILIDADE"].iloc[0]) if not df_sin_res.empty and "CORTE CONFIABILIDADE" in df_sin_res.columns else 0.0
        corte_central_val = float(df_sin_res["CORTE TOTAL"].iloc[0]) if not df_sin_res.empty and "CORTE TOTAL" in df_sin_res.columns else (corte_en_val + corte_conf_val)
        cdist_val = float(df_sin_res["CORTE DIST"].iloc[0]) if not df_sin_res.empty and "CORTE DIST" in df_sin_res.columns else 0.0
        curtailment_total_sistema = corte_central_val + cdist_val

        lim_det_val = str(df_corte_res["LIMITE_DETERMINANTE"].iloc[0]) if "LIMITE_DETERMINANTE" in df_corte_res.columns else "NENHUM"
        deficit_val = float(df_sin_res["DEFICIT"].iloc[0]) if not df_sin_res.empty and "DEFICIT" in df_sin_res.columns else 0.0

        st.markdown("<hr style='margin: 1rem 0;'>", unsafe_allow_html=True)
        st.markdown("#### 📊 Resultados da Simulação What-If")

        # Cards KPIs do cabeçalho
        kw1, kw2, kw3, kw4, kw5 = st.columns(5)
        kw1.metric("Balanço SIN", f"{bal_sin_val:,.1f} MW", delta="Sobra Energética" if bal_sin_val < 0 else "Requer Despacho", delta_color="inverse")

        if cdist_val > 0.01:
            kw2.metric(
                "Curtailment",
                f"{curtailment_total_sistema:,.1f} MW",
                help=(
                    f"Soma de Corte Centralizado ({corte_central_val:,.1f} MW) + Distribuição ({cdist_val:,.1f} MW). "
                )
            )
            kw3.metric(
                "Corte Energético",
                f"{corte_en_val:,.1f} MW",
                f"{(corte_en_val/corte_central_val*100 if corte_central_val>0 else 0):.1f}% do central",
                delta_color="off"
            )
            kw4.metric(
                "Corte Confiabilidade",
                f"{corte_conf_val:,.1f} MW",
                f"{(corte_conf_val/corte_central_val*100 if corte_central_val>0 else 0):.1f}% do central",
                delta_color="off"
            )
            kw5.metric(
                "Corte Distribuição",
                f"{cdist_val:,.1f} MW",
                delta="MMGD",
                delta_color="inverse",
                help="Sobra energética que excedeu os pisos mínimos de geração das usinas centralizadas"
            )
        else:
            kw2.metric(
                "Curtailment",
                f"{corte_central_val:,.1f} MW",
                help="Corte aplicado integralmente nas usinas centrais (EOL + UFV). Indicador calculado nesta interface."
            )
            kw3.metric(
                "Corte Energético",
                f"{corte_en_val:,.1f} MW",
                f"{(corte_en_val/corte_central_val*100 if corte_central_val>0 else 0):.1f}%",
                delta_color="off"
            )
            kw4.metric(
                "Corte Confiabilidade",
                f"{corte_conf_val:,.1f} MW",
                f"{(corte_conf_val/corte_central_val*100 if corte_central_val>0 else 0):.1f}%",
                delta_color="off"
            )
            if deficit_val > 0.01:
                kw5.metric("Déficit SIN", f"{deficit_val:,.1f} MW", delta="Falta Suprimento", delta_color="inverse")
            else:
                kw5.metric("Gargalo Ativo", lim_det_val, help="Gargalo determinante na exportação")

        # Bloco HTML 'Fechamento Global do Balanço Energético do SIN'
        html_sin = render_sin_national_balance_html(df_final=df_final_res, df_bal=df_bal_res)
        st.html(html_sin)
