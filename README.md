# Curtailment - Balanco de Demanda

Ferramenta para prospecção de curtailment de fontes renováveis no Sistema Interligado Nacional (SIN).

## Sobre

O **Curtailment** é uma aplicação desenvolvida para calcular e prospectar o corte de geração de fontes eólicas e fotovoltaicas centralizadas no SIN, considerando restrições energéticas e de confiabilidade da rede elétrica.

A ferramenta realiza o balanço horário entre demanda e geração, categorizando o curtailment em:
- **Energético**: excedente de geração no SIN mesmo após minimização das fontes despacháveis
- **Confiabilidade**: restrição de escoamento entre regiões elétricas (ExpNE e N+NE para SE/CO)

## Funcionalidades

- Cálculo de curtailment horário por subsistema e fonte (EOL/UFV)
- Categorização entre curtailment energético e por confiabilidade
- Análise probabilística com múltiplos cenários de geração renovável e perfis de demanda
- Curvas de permanência mensal e anual
- Interface gráfica via Streamlit para visualização dos resultados
- Saída em formato Parquet organizada hierarquicamente

## Instalação

### Opção 1: Executável (Windows)

Baixe o instalador na página de [Releases](https://github.com/matheusvilella/curtailment-app/releases/latest) e execute. Não requer Python instalado.

### Opção 2: Python

Requisitos: Python 3.11+

```bash
# Clone o repositório
git clone https://github.com/matheusvilella/curtailment-app.git
cd curtailment-app

# Instale as dependências
pip install streamlit pandas pyarrow plotly openpyxl duckdb

# Execute
streamlit run source/app.py
```

## Uso

### Via Executável

1. Execute `Curtailment.exe`
2. O navegador abrirá automaticamente com a interface
3. Carregue os arquivos de entrada na aba correspondente
4. Clique em "Executar Algoritmo de Curtailment"
5. Visualize e baixe os resultados

### Via Python

```bash
streamlit run source/app.py
```

## Arquivos de Entrada

Coloque os arquivos CSV na pasta `input/`:

| Arquivo | Descrição |
|---------|-----------|
| `carga.csv` | Perfis horários de demanda por subsistema |
| `gersim.csv` | Limites de geração UHE/UTE por subsistema |
| `gerns.csv` | Cenários de geração EOL/UFV/PCH/PCT |
| `mmgd.csv` | Projeção de geração MMGD |
| `limites.csv` | Limites de intercâmbio entre subsistemas |

## Documentação

Documentação completa disponível em: [https://matheusvilella.github.io/curtailment-app-public](https://matheusvilella.github.io/curtailment-app-public)

## Licença

Este projeto está licenciado sob a licença MIT.

---

**Versão:** 1.0  
**Data:** 01/09/2026  
**Desenvolvido por:** ONS - Operador Nacional do Sistema Elétrico
