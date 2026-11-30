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

Baixe o instalador na página de [Releases](https://github.com/ONSBR/dash_curtailment/releases/latest) e execute. Não requer Python instalado.

Link direto para a versão mais recente: [setup_curtailment.exe](https://github.com/ONSBR/dash_curtailment/releases/latest/download/setup_curtailment.exe)

Na instalação, é obrigatório aceitar os Termos de Uso e Política de Privacidade. Para instalação silenciosa (`/SILENT` ou `/VERYSILENT`, ex.: distribuição pela TI), o aceite deve ser informado pelo parâmetro `/ACEITO_TERMOS`; sem ele, o instalador encerra sem instalar (código de saída 1):

```
setup_curtailment.exe /VERYSILENT /ACEITO_TERMOS
```

### Opção 2: Python

Requisitos: Python 3.11+

```bash
# Clone o repositório
git clone https://github.com/ONSBR/dash_curtailment.git
cd dash_curtailment

# Instale as dependências
pip install -r requirements.txt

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

## Publicando uma nova versão

O instalador é gerado e publicado pelo GitHub Actions (`.github/workflows/release.yml`):

1. Em `release-notes.json`, suba o campo `version` (formato `X.Y.Z`) e adicione a entrada correspondente em `releases`, com `date`, `features` e `bugs`.
2. Abra um PR para a `main` e faça o merge.
3. O workflow gera o `setup_curtailment.exe` e publica a Release `vX.Y.Z`, com as notas montadas a partir do `release-notes.json`.

Em todo PR (exceto os que mudam apenas documentação) e antes de publicar, o próprio workflow testa o instalador num Windows do GitHub: instala em modo silencioso, confere a versão registrada, roda uma simulação com dados sintéticos (`tests/smoke/gerar_dados_teste.py`) e abre a interface num navegador sem tela. Se algum teste falhar, nada é publicado. As evidências (logs e captura da tela inicial) ficam nos artefatos da execução.

Para gerar um instalador de teste sem publicar, use **Actions → Build e Release → Run workflow**. O arquivo fica disponível por 14 dias nos artefatos da execução.

## Documentação

Documentação completa disponível em: [https://onsbr.github.io/dash_curtailment](Github)

Tutorial de uso da ferramenta disponível em: [https://www.youtube.com/watch?v=5yjJGKlkzMI](YouTube)

## Licença

Este projeto está licenciado sob a licença Apache 2.0

---

**Versão:** 1.0  
**Data:** 01/12/2026  
**Desenvolvido por:** ONS - Operador Nacional do Sistema Elétrico
