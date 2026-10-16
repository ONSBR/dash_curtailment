# Metodologia

## Definição de Curtailment

O curtailment (corte) ocorre quando uma usina geradora reduz sua geração em função de um comando externo. As Resoluções ANEEL 1030/2022 e 1073/2023 categorizam o curtailment em três tipos:

| Tipo | Descrição |
|------|-----------|
| **Energético** | Desequilíbrio entre carga e geração no sistema |
| **Confiabilidade** | Restrição de fluxo nos equipamentos da rede elétrica |
| **Indisponibilidade Externa** | Indisponibilidades em instalações externas às usinas |

Esta ferramenta prospecciona e quantifica os tipos **energético** e **confiabilidade**, que ocorrem com a rede básica em configuração completa.

---

## Cálculo do Curtailment Energético

O curtailment energético ocorre quando há excedente de geração no SIN, mesmo após a minimização das fontes despacháveis.

### Ordem de Atendimento à Demanda

1. **Geração fora da Rede Básica**: MMGD, PCHs, PCTs
2. **Geração Despachável Mínima**: UHEs (geração hidráulica mínima) e UTEs (inflexibilidade)
3. **Fontes Renováveis**: EOL e UFV atendem a parcela restante

### Lógica de Corte

```
balanço_SIN = demanda_SIN - geração_prevista(EOL, UFV, PCH, PCT, MMGD) - geração_mínima(UHE, UTE)

Se balanço_SIN < 0:
    corte_energético = min(-balanço_SIN, potencial_EOL+UFV)
    → Distribuir proporcionalmente entre EOL e UFV por subsistema
```

Quando a previsão de geração EOL+UFV supera a parcela de demanda disponível, o excedente é cortado **proporcionalmente** às expectativas de geração de cada fonte.
O corte é sempre limitado à geração renovável disponível. Se ainda houver
geração excedente após EOL e UFV chegarem a zero, o resultado registra
`CORTE DIST`: o corte adicional necessário, não aplicado a outras fontes nesta
versão. Assim, não há geração negativa nem superestimação do curtailment
renovável.

---

## Cálculo do Curtailment por Confiabilidade

O curtailment por confiabilidade ocorre quando há limitação da capacidade de escoamento entre regiões elétricas.

### Regiões Avaliadas

O estudo considera dois limites de exportação, calculados simultaneamente:

| Limite | Região | Fluxos que o identificam no arquivo de entrada |
|---|---|---|
| **NNE** | Norte + Nordeste para SE/CO | 3→1 e 4→1 |
| **NE** | Nordeste para os demais subsistemas | 3→4 e 3→1 |

O limite NNE é composto por:
- Bipolos do Xingu
- FNS (Furnas-Norte-Sul)
- FNESE (Nordeste para Sudeste)

### Lógica de Corte

```
capacidade_máxima_NNE = demanda_NNE + limite_transmissão_NNE
capacidade_máxima_NE  = demanda_NE  + limite_transmissão_NE

balanço_NNE = capacidade_máxima_NNE - geração_prevista - geração_mínima
balanço_NE  = capacidade_máxima_NE  - geração_prevista - geração_mínima

O atendimento das restrições é feito em cascata: primeiro o corte necessário
no NE é aplicado à renovável do próprio NE; depois, o corte adicional de N+NE
é aplicado preferencialmente ao Norte e, apenas se necessário, ao NE. Assim,
o atendimento do limite N+NE nunca desfaz o atendimento do limite específico
do NE. A saída registra `LIMITE_DETERMINANTE` e as parcelas
`CORTE_CONF_POR_NNE` e `CORTE_CONF_POR_NE` para rastrear a causa.

Quando a renovável disponível não basta para atender um limite, não há corte
fictício: `VIOLACAO_LIMITE_NE` ou `VIOLACAO_LIMITE_NNE` registra o residual
positivo em MW.
```

---

## Categorização do Curtailment

Os dois tipos de curtailment podem ocorrer simultaneamente. A parcela de corte
que elimina a sobra do SIN é classificada como **energética**; qualquer corte
renovável adicional exigido pelos limites de exportação é classificado como
**confiabilidade**. Em todos os casos, a soma das parcelas é limitada ao
potencial físico de EOL+UFV.

### Caso 1: Corte Energético Dominante

Quando o corte energético distribuído para NNE é **maior** que o corte por confiabilidade:

| Variável | Valor |
|----------|-------|
| Curtailment Total | Energético SIN |
| Curtailment Confiabilidade | 0 |
| Curtailment Energético | Energético SIN |

### Caso 2: Corte por Confiabilidade Dominante

Quando o corte por confiabilidade no NNE é **maior** que o corte energético distribuído:

| Variável | Valor |
|----------|-------|
| Curtailment Total | Confiabilidade NNE |
| Curtailment Confiabilidade | Conf. NNE - Energ. NNE |
| Curtailment Energético | Energ. NNE |

---

## Completar o Atendimento à Demanda

Após o cálculo do curtailment, o balanço restante é atendido pela geração despachável:

1. **Geração Hidráulica Adicional**
   - Distribui proporcionalmente entre subsistemas
   - Verifica primeiro o limite NE e depois o limite NNE

2. **Geração Térmica Adicional**
   - Distribui proporcionalmente entre subsistemas
   - Verifica primeiro o limite NE e depois o limite NNE

3. **Déficit** (se houver)
   - Registrado quando a demanda não pode ser atendida integralmente

4. **Corte na distribuição** (se houver)
   - Registrado em `CORTE DIST` quando a geração não cortável ainda excede a
     carga após EOL e UFV serem reduzidas ao mínimo físico

---

## Análise Probabilística

A ferramenta combina múltiplos cenários para gerar estatísticas:

### Cenários de Entrada

| Insumo | Cenários |
|--------|----------|
| **Demanda** | 'A' Perfis por mês (Sábado, Domingo, Demanda Máxima, Dia Útil Alta/Média/Baixa, etc) |
| **EOL + UFV + PCH + PCT** | 'B' perfis horários |
| **MMGD** | 'C' perfis horários |
| **UHE + UTE** | 'D' perfis horários |
| **LIMITE NNE->SE/CO ** | 'E' perfis horários |

### Combinação

Os cenários são combinados de forma **independente**, gerando milhares de combinações por mês. Cada combinação tem uma probabilidade associada, permitindo calcular:

- Média ponderada do curtailment
- Distribuição de curtailment por hora
- Curvas de permanência (percentis P5, P25, P50, P75, P95)
- Acesso ao resultado completo dos balanços horários

Além disso, cenários de CASOS são combinados entre si, podendo gerar comparação entre revisões do estudo diferentes.
