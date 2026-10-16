# Arquivos de Entrada

Os arquivos de entrada devem ser colocados na pasta `input/` em formato CSV.

---

## Visão Geral

| Arquivo | Obrigatório | Descrição |
|---------|-------------|-----------|
| `carga.csv` | Sim | Perfis horários de demanda |
| `gersim.csv` | Sim | Limites de geração UHE e UTE |
| `gerns.csv` | Sim | Cenários de geração EOL, UFV, PCH, PCT |
| `mmgd.csv` | Sim | Projeção de geração MMGD |
| `limites.csv` | Sim | Limites de intercâmbio |

---

## carga.csv

Perfis horários de demanda por subsistema.

### Colunas

| Coluna | Tipo | Descrição |
|--------|------|-----------|
| `CASO` | string | Identificador do caso |
| `DATA` | datetime | Data de referência |
| `ANO` | int | Ano |
| `MES` | int | Mês (1-12) |
| `HORA` | int | Hora (0-23) |
| `SUBSISTEMA` | string | Nome do subsistema (SECO, S, NE, N) |
| `CODSUBS` | int | Código do subsistema (1=SE/CO, 2=S, 3=NE, 4=N) |
| `PERFIL` | string | Tipo de perfil de carga |
| `OCORRENCIA_CENARIO` | float | Frequência de ocorrência (0-1) |
| `VALOR` | float | Demanda em MW |
| `PATAMAR` | int | Patamar de carga |

### Perfis de Carga

| Perfil | Descrição |
|--------|-----------|
| `Sabado` | Perfil típico de sábados |
| `Domingo` | Perfil típico de domingos e feriados |
| `DemandaMaxima` | Dia de demanda máxima do mês |
| `Alta` | Dia útil - alta probabilidade |
| `Media` | Dia útil - média probabilidade |
| `Baixa` | Dia útil - baixa probabilidade |

Multiplos perfis de carga não são obrigatórios, cabendo ao usuário colocar quantos perfis achar necessário.

### Exemplo

```csv
CASO,DATA,ANO,MES,HORA,SUBSISTEMA,CODSUBS,PERFIL,OCORRENCIA_CENARIO,VALOR,PATAMAR
PEN-2026,2026-05-01 00:00:00,2026,5,0,SECO,1,Alta,0.429,41100.97,2
PEN-2026,2026-05-01 00:00:00,2026,5,0,SECO,1,Baixa,0.077,38639.74,2
```

---

## gersim.csv

Limites de geração das fontes despacháveis (UHE e UTE).

### Colunas

| Coluna | Tipo | Descrição |
|--------|------|-----------|
| `CASO` | string | Identificador do caso |
| `DATA` | datetime | Data de referência |
| `ANO` | int | Ano |
| `MES` | int | Mês (1-12) |
| `HORA` | int | Hora (0-23) |
| `SUBSISTEMA` | string | Nome do subsistema |
| `CODSUBS` | int | Código do subsistema |
| `CENARIO` | string | Identificador do cenário |
| `FONTE` | string | Tipo de fonte (UHE, UTE) |
| `Geracao_Min` | float | Geração mínima em MW |
| `Geracao_Max` | float | Geração máxima em MW |
| `OCORRENCIA_CENARIO` | float (opcional) | Probabilidade do cenário (0-1). Se omitido, assume equiprobabilidade |

### Exemplo

```csv
CASO,DATA,ANO,MES,HORA,SUBSISTEMA,CODSUBS,CENARIO,FONTE,Geracao_Min,Geracao_Max
PEN-2026,2026-05-01 00:00:00,2026,5,0,SECO,1,PEN-2026,UTE,2029.05,8618.94
PEN-2026,2026-05-01 00:00:00,2026,5,0,SECO,1,PEN-2026,UHE,14503.91,48126.95
```

---

## gerns.csv

Cenários de geração das fontes renováveis e não simuladas.

### Colunas

| Coluna | Tipo | Descrição |
|--------|------|-----------|
| `CASO` | string | Identificador do caso |
| `DATA` | datetime | Data de referência |
| `ANO` | int | Ano |
| `MES` | int | Mês (1-12) |
| `HORA` | int | Hora (0-23) |
| `SUBSISTEMA` | string | Nome do subsistema |
| `CODSUBS` | int | Código do subsistema |
| `CENARIO` | int/string | Identificador do cenário (1, 2, 3, ..., 31) |
| `FONTE` | string | Tipo de fonte (EOL, UFV, PCH, PCT) |
| `Geracao_Min` | float | Geração mínima em MW (Geração Tipo III para EOL/UFV; 0 por padrão) |
| `Geracao_Max` | float | Geração máxima em MW |
| `OCORRENCIA_CENARIO` | float (opcional) | Probabilidade do cenário (0-1). Se omitido, assume equiprobabilidade |

### Fontes

| Fonte | Descrição | Pode sofrer curtailment |
|-------|-----------|------------------------|
| `EOL` | Eólica centralizada | Sim |
| `UFV` | Fotovoltaica centralizada | Sim |
| `PCH` | Pequena Central Hidrelétrica | Não |
| `PCT` | Pequena Central Térmica | Não |

O estudo considera que PCH/PCT não participam do rateio de curtailment. Para EOL e UFV, `Geracao_Min` define a Geração Tipo III: caso seja superior a 0, a usina só é cortada até esse valor, direcionando qualquer corte excedente para `CORTE DIST`.

### Exemplo

```csv
CASO,DATA,ANO,MES,HORA,SUBSISTEMA,CODSUBS,CENARIO,FONTE,Geracao_Min,Geracao_Max
PEN-2026,2026-05-01 00:00:00,2026,5,0,SE/CO,1,1,EOL,0,289.05
PEN-2026,2026-05-01 00:00:00,2026,5,0,NE,3,1,UFV,0,1523.40
```

---

## mmgd.csv

Projeção de geração da Micro e Minigeração Distribuída.

### Colunas

| Coluna | Tipo | Descrição |
|--------|------|-----------|
| `CASO` | string | Identificador do caso |
| `DATA` | datetime | Data de referência |
| `ANO` | int | Ano |
| `MES` | int | Mês (1-12) |
| `HORA` | int | Hora (0-23) |
| `SUBSISTEMA` | string | Nome do subsistema |
| `CODSUBS` | int | Código do subsistema |
| `CENARIO` | string | Identificador do cenário (ex: 4MD) |
| `FONTE` | string | Tipo de fonte (MMGD) |
| `Geracao_Min` | float | Geração mínima em MW |
| `Geracao_Max` | float | Geração máxima em MW |
| `OCORRENCIA_CENARIO` | float (opcional) | Probabilidade do cenário (0-1). Se omitido, assume equiprobabilidade |

### Observação

O estudo padrão considera `Geracao_Min = Geracao_Max`, indicando que a MMGD não participa do rateio de curtailment. Caso a coluna `OCORRENCIA_CENARIO` seja informada em `gerns.csv`, `gersim.csv` ou `mmgd.csv`, a probabilidade conjunta do cenário de geração resulta do produto das probabilidades informadas. Se omitida, adota-se distribuição equiprovável ($1/N$).

### Exemplo

```csv
CASO,DATA,ANO,MES,HORA,SUBSISTEMA,CODSUBS,CENARIO,FONTE,Geracao_Min,Geracao_Max
PEN-2026,2026-05-01 00:00:00,2026,5,0,Sudeste,1,4MD,MMGD,120.1,120.1
```

---

## limites.csv

Limites de intercâmbio entre subsistemas.

### Colunas

| Coluna | Tipo | Descrição |
|--------|------|-----------|
| `CASO` | string | Identificador do caso |
| `codigo_limite` | int | Código do agrupamento de intercâmbio |
| `NOME_LIMITE` | string | Nome do limite |
| `DATA` | date | Data de referência |
| `ANO` | int | Ano |
| `MES` | int | Mês (1-12) |
| `HORA` | int | Hora (0-23) |
| `PATAMAR` | int | Patamar de carga |
| `VALOR` | float | Limite de fluxo em MW |
| `SUBSISTEMA_DE1`, `SUBSISTEMA_PARA1`, `SUBSISTEMA_DE2`, `SUBSISTEMA_PARA2` | int | Componentes do fluxo que identificam o limite |

### Limites Obrigatórios

Cada chave `(CASO, ANO, MES, HORA, PATAMAR)` deve ter exatamente duas linhas:

| Limite | Fluxo 1 | Fluxo 2 |
|---|---|---|
| NNE | 3 → 1 | 4 → 1 |
| NE | 3 → 4 | 3 → 1 |

O nome e o código do limite são livres: a ferramenta identifica cada limite
pelos quatro campos de fluxo. A validação interrompe o processamento se uma
das duas linhas estiver ausente, duplicada ou tiver valor inválido.

Quando houver somente um par de limites para uma hora, ele é aplicado a todos
os perfis de carga daquela hora, mesmo que seus patamares sejam diferentes. Se
o estudo requer limites distintos por patamar na mesma hora, inclua um par NNE
+ NE para cada `(HORA, PATAMAR)` correspondente.

### Exemplo

```csv
CASO,codigo_limite,NOME_LIMITE,DATA,ANO,MES,HORA,PATAMAR,VALOR,SUBSISTEMA_DE1,SUBSISTEMA_PARA1,SUBSISTEMA_DE2,SUBSISTEMA_PARA2
PEN-2026,14,Agrint 14,2026-05-01,2026,5,0,2,16407,3,1,4,1
PEN-2026,2,Exp NE,2026-05-01,2026,5,0,2,14000,3,4,3,1
```

---

## Templates

Arquivos de exemplo com as colunas estão disponíveis na pasta `template/` para referência.
