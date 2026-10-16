# Arquivos de Saída

Os resultados são gerados em formato **Parquet** com estrutura hierárquica otimizada para consultas via DuckDB.

---

## Estrutura de Pastas

```
output/
├── curtailment_SIN.parquet
├── curtailment_SUDESTE.parquet
├── curtailment_SUL.parquet
├── curtailment_NORDESTE.parquet
├── curtailment_NORTE.parquet
│
├── SIN/
│   ├── diagnosticos_balanco.parquet
│   ├── diagnosticos_balanco_hora.parquet
│   ├── 2027/
│   │   ├── cortes_mensais.parquet
│   │   ├── curva_permanencia_anual.parquet
│   │   ├── 01/
│   │   │   ├── curtailment.parquet
│   │   │   ├── balanco.parquet
│   │   │   ├── cortes_por_hora.parquet
│   │   │   ├── cortes_por_hora_perfil.parquet
│   │   │   └── curva_permanencia_mensal.parquet
│   │   ├── 02/
│   │   │   └── ...
│   │   └── ...
│   ├── 2028/
│   │   └── ...
│   └── ...
│
├── SUDESTE/
│   └── (mesma estrutura)
├── SUL/
│   └── (mesma estrutura)
├── NORDESTE/
│   └── (mesma estrutura)
└── NORTE/
    └── (mesma estrutura)
```

---

## Descrição dos Arquivos

### Nível Raiz do Output

| Arquivo | Descrição |
|---------|-----------|
| `curtailment_{SUBSISTEMA}.parquet` | Dados brutos de curtailment por subsistema (todas as combinações de cenários) |

### Nível Subsistema (`output/{SUBSISTEMA}/`)

| Arquivo | Descrição |
|---------|-----------|
| `diagnosticos_balanco.parquet` | Indicadores consolidados de fechamento elétrico e limites para o horizonte |
| `diagnosticos_balanco_hora.parquet` | Indicadores consolidados de fechamento elétrico e limites por hora média |

### Nível Ano

| Arquivo | Descrição |
|---------|-----------|
| `cortes_mensais.parquet` | Cortes esperados mensais em MWmed, ponderados por cenário e perfil de carga |
| `curva_permanencia_anual.parquet` | Curva de permanência com percentis anuais |

### Nível Mês

| Arquivo | Descrição |
|---------|-----------|
| `curtailment.parquet` | Dados detalhados de curtailment do mês |
| `balanco.parquet` | Balanço horário, em formato largo, por cenário e perfil de carga |
| `cortes_por_hora.parquet` | Cortes médios por hora (ponderados) |
| `cortes_por_hora_perfil.parquet` | Cortes médios por hora e por perfil de carga |
| `curva_permanencia_mensal.parquet` | Curva de permanência com percentis mensais |

---

## Schema dos Arquivos

### curtailment.parquet (detalhado)

| Coluna | Tipo | Descrição |
|--------|------|-----------|
| `ANO` | int | Ano |
| `MES` | int | Mês |
| `HORA` | int | Hora (0-23) |
| `SUBSISTEMA` | string | Subsistema |
| `CENARIO` | int | Cenário de geração renovável |
| `PERFIL` | string | Perfil de carga |
| `CORTE_TOTAL` | float | Curtailment total em MW |
| `CORTE_ENERGETICO` | float | Curtailment energético em MW |
| `CORTE_CONFIABILIDADE` | float | Curtailment por confiabilidade em MW |
| `CORTE_EOL` | float | Curtailment eólico em MW |
| `CORTE_UFV` | float | Curtailment fotovoltaico em MW |
| `PROBABILIDADE` | float | Probabilidade do cenário |

### Diagnósticos dos Limites de Exportação

Os arquivos detalhados também mantêm, para cada combinação horária, os campos
`LIMITE_NNE`, `LIMITE_NE` e `LIMITE_DETERMINANTE`. Os balanços
`BALANCO_ELETRICO_NNE` (na linha agregada N+NE) e `BALANCO_ELETRICO_NE` (na
linha Nordeste) permitem auditar o atendimento das duas restrições. As
parcelas `CORTE_CONF_POR_NNE` e `CORTE_CONF_POR_NE` identificam a origem do
curtailment de confiabilidade no SIN.

Os diagnósticos físicos adicionais são:

| Variável | Linha em que aparece | Significado |
|---|---|---|
| `CORTE DIST` | SIN | Corte adicional necessário após esgotar o potencial EOL/UFV. Nesta versão é diagnóstico: não é aplicado a outras fontes. |
| `VIOLACAO_LIMITE_NE` | Nordeste | Residual do limite de exportação do NE que não pôde ser eliminado pelo potencial renovável. |
| `VIOLACAO_LIMITE_NNE` | SIN (e agregado interno N+NE) | Residual do limite N+NE que não pôde ser eliminado pelo potencial renovável. |

Para uma hora, o fechamento energético do SIN deve obedecer a
`carga - geração - déficit + corte dist = 0`, salvo arredondamento dos arquivos.
Essas variáveis também acompanham o `curtailment.parquet` detalhado de cada
mês; as tabelas probabilísticas de cortes permanecem restritas às variáveis de
curtailment.

### Cálculo de `Corte_MWmed`

A probabilidade do cenário de geração $P(\text{cenário})$ corresponde à ponderação informada em `OCORRENCIA_CENARIO` (produto das probabilidades informadas em `gerns`, `gersim` e `mmgd`) ou, na ausência desta, a $1/N$ (distribuição equiprovável para as $N$ combinações observadas). O perfil de carga usa a sua probabilidade de ocorrência no mês ($P(\text{perfil})$); esses pesos somam 1 em cada hora.

Para uma variável de corte, o valor mensal é:

`Corte_MWmed = Σ(hora, cenário, perfil)[P(cenário) × P(perfil) × corte] / 24`

O denominador é 24 porque a probabilidade do perfil já contém a fração de dias
do mês. Dividir novamente pelo número de dias reduziria o valor e misturaria
MW com MWmed.

### curva_permanencia_*.parquet

| Coluna | Tipo | Descrição |
|--------|------|-----------|
| `VARIAVEL` | string | Variável (CORTE_TOTAL, CORTE_ENERGETICO, CORTE_CONFIABILIDADE) |
| `PERCENTUAL` | float | Percentual de excedência (0-100) |
| `VALOR` | float | Valor em MW |

---

## Consultas com DuckDB

### Carregar dados de um subsistema

```python
import duckdb

# Carregar todos os meses de 2027 do SIN
df = duckdb.query("""
    SELECT * FROM read_parquet('output/SIN/2027/*/curtailment.parquet')
""").df()
```

### Agregar cortes mensais

```python
df = duckdb.query("""
    SELECT
        ANO,
        MES,
        VARIAVEL,
        Corte_MWmed
    FROM read_parquet('output/SIN/2027/cortes_mensais.parquet')
    ORDER BY ANO, MES
""").df()
```

### Curva de permanência por ano

```python
df = duckdb.query("""
    SELECT * 
    FROM read_parquet('output/SIN/2027/curva_permanencia_anual.parquet')
    WHERE VARIAVEL = 'CORTE_TOTAL'
    ORDER BY PERCENTUAL
""").df()
```

### Filtrar por perfil de carga

```python
df = duckdb.query("""
    SELECT * 
    FROM read_parquet('output/SIN/2027/01/cortes_por_hora_perfil.parquet')
    WHERE PERFIL = 'Domingo'
""").df()
```

---

## Tamanho Estimado

Para um horizonte típico de 4 anos (48 meses) e 5 subsistemas:

| Componente | Quantidade | Tamanho Estimado |
|------------|------------|------------------|
| Arquivos Parquet | ~1.500 | 50-100 MB |
| Cenários por mês | 31 × 6 = 186 | - |
| Horas por cenário | 24 | - |
| **Total de registros** | ~20 milhões | - |

O formato Parquet com compressão oferece excelente performance de leitura para análises interativas.
