# Interface

A aplicação possui uma interface gráfica desenvolvida em **Streamlit** para facilitar o uso.

---

## Visão Geral

A interface é dividida em seções:

1. **Entrada de Dados** - Upload e visualização dos arquivos de entrada
2. **Processamento** - Execução do algoritmo de curtailment
3. **Resultados** - Visualização e download das saídas

---

## Entrada de Dados

### Upload de Arquivos

Os arquivos podem ser carregados de duas formas:

1. **Automático**: Coloque os CSVs na pasta `input/` antes de iniciar a aplicação
2. **Upload**: Use o componente de upload na interface

### Preview dos Dados

Testes de compatibilidade entre as entradas são feitos garantindo que não falte dados para determinada hora/mês/ano.
Após carregar os arquivos, a interface exibe:

- Quantidade de registros por arquivo
- Período coberto (anos e meses)
- Subsistemas identificados
- Gráficos de validação

---

## Processamento

### Execução

1. Verifique se todos os 5 arquivos de entrada foram carregados
2. Clique em **"Executar Algoritmo de Curtailment"**
3. Acompanhe o progresso pelas 15 etapas exibidas

### Etapas do Processamento

| Etapa | Descrição |
|-------|-----------|
| 1 | Inicialização |
| 2 | Leitura dos arquivos de entrada |
| 3 | Validação dos dados |
| 4-6 | Preparação dos cenários |
| 7-9 | Cálculo do balanço energético |
| 10-11 | Cálculo do curtailment |
| 12-13 | Categorização (energético/confiabilidade) |
| 14 | Geração dos arquivos de saída |
| 15 | Finalização |

### Métricas

Ao final do processamento, são exibidos:

- Arquivos gerados (quantidade)
- Tamanho total (MB)

---

## Resultados

### Abas de Visualização

| Aba | Conteúdo |
|-----|----------|
| **Cortes Mensais** | Gráfico de barras com curtailment mensal por tipo |
| **Cortes por Hora** | Gráfico de linha com perfil horário médio |
| **Curva de Permanência Anual** | Distribuição de probabilidade anual |
| **Curva de Permanência Mensal** | Distribuição de probabilidade por mês |

### Filtros Disponíveis

- **Subsistema**: SIN, SUDESTE, SUL, NORDESTE, NORTE
- **Ano**: Anos do horizonte
- **Mês**: Meses específicos (onde aplicável)
- **Variável**: CORTE_TOTAL, CORTE_ENERGETICO, CORTE_CONFIABILIDADE

### Download de Arquivos

Cada seção possui botões para download dos arquivos Parquet correspondentes.

---

## Limpar Resultados

Para executar um novo caso:

1. Navegue até o final da seção de resultados
2. Clique em **"Limpar Resultados"**
3. A interface retorna à tela de entrada de dados

---

## Capturas de Tela

### Tela de Entrada
*Visualização dos arquivos carregados com validação*

### Tela de Processamento
*Barra de progresso com etapas detalhadas*

### Tela de Resultados
*Gráficos interativos e opções de download*

---

## Dicas de Uso

1. **Primeiro uso**: Execute com os dados de exemplo para familiarizar-se com a interface
2. **Validação**: Sempre verifique os previews antes de executar
3. **Performance**: Para muitos cenários, o processamento pode levar alguns minutos a depender da máquina que está sendo rodada
4. **Download**: Baixe os Parquets para análises avançadas em Python/DuckDB
