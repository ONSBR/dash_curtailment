# Limitações

Esta seção descreve as limitações conhecidas da ferramenta e considerações para seu uso.

---

## Escopo Metodológico

### Tipos de Curtailment

A ferramenta calcula apenas:
- **Curtailment Energético**: desequilíbrio carga-geração no SIN
- **Curtailment por Confiabilidade**: limite de escoamento NNE → SE/CO

**Não são considerados**:
- Curtailment por indisponibilidade externa (contingências na rede)
- Restrições internas aos subsistemas
- Restrições de rampa das fontes despacháveis
- Unit commitment detalhado

### Fontes que Sofrem Curtailment

Apenas **EOL** e **UFV** centralizadas participam do rateio de curtailment.

As seguintes fontes **não sofrem curtailment**:
- MMGD (Micro e Minigeração Distribuída)
- PCH (Pequenas Centrais Hidrelétricas)
- PCT (Pequenas Centrais Térmicas)

Quando existe sobra após cortar toda a oferta de UFV e EOL, é considera a variável Corte na Distribuição alocando esse excedente de geração.

### Região de Confiabilidade

O estudo considera apenas a restrição de escoamento **Norte + Nordeste → Sudeste/Centro-Oeste**.

Não são consideradas:
- Restrições internas ao Nordeste
- Restrições Sul → Sudeste
- Restrições de importação

---

## Limitações Computacionais

### Número de Cenários

A quantidade de cenários cresce rapidamente com os dados de entrada:

```
Exemplo: Total de cenários = Cenários_EOL/UFV × Perfis_Carga × Meses × Horas
                  = 31 × 6 × 48 × 24 = 214.272 por subsistema
```

### Tempo de Processamento

| Cenários EOL/UFV | Tempo Estimado |
|------------------|----------------|
| 31 (padrão) | 2-5 minutos |
| 100 | 10-20 minutos |
| 200 | 30-60 minutos |

O tempo varia conforme:
- Hardware disponível (CPU, RAM)
- Horizonte de estudo (número de meses)

### Uso de Memória

| Cenários EOL/UFV | RAM Estimada |
|------------------|--------------|
| 31 | 2-4 GB |
| 100 | 8-12 GB |
| 200 | 16-24 GB |

**Recomendação**: Para mais de 100 cenários, considere:
- Processar um ano por vez
- Usar máquina com mais memória
- Dividir os cenários em lotes

### Tamanho dos Arquivos de Saída

| Cenários EOL/UFV | Tamanho Estimado |
|------------------|------------------|
| 31 | 50-100 MB |
| 100 | 150-300 MB |
| 200 | 300-600 MB |

---

## Limitações da Interface

### Visualização com Muitos Cenários

Com centenas de cenários, os gráficos da interface podem:
- Demorar para renderizar
- Ficar menos responsivos aos filtros
- Consumir mais memória do navegador

**Solução**: Para análises detalhadas, exporte os Parquets e use Pandas/DuckDB.

### Tamanho Máximo de Upload

O Streamlit tem limite padrão de **200 MB** por arquivo de upload.

Se seus arquivos de entrada forem maiores:
1. Coloque diretamente na pasta `input/`
2. Ou aumente o limite no `config.toml`

---

## Validação dos Resultados

### Backtesting

Comparações com dados verificados mostraram que a ferramenta pode **subestimar** o curtailment real quando:

- Geração térmica opera acima da inflexibilidade (CMO elevado)
- Demanda real é menor que a projetada (temperaturas amenas)
- Existem restrições internas aos subsistemas (não modeladas)

### Recomendações

1. **Interpretar como referência**: Os resultados indicam tendências, não previsões exatas
2. **Sensibilidades**: Execute múltiplos casos com diferentes premissas
3. **Atualização**: Revise os insumos periodicamente com dados mais recentes

---

## Requisitos de Sistema

### Mínimos

| Componente | Requisito |
|------------|-----------|
| Sistema Operacional | Windows 10/11, Linux, macOS |
| Python | 3.11+ (se executar via código) |
| RAM | 4 GB |
| Disco | 1 GB livre |

### Recomendados

| Componente | Requisito |
|------------|-----------|
| RAM | 8-16 GB |
| CPU | 4+ cores |
| Disco | SSD |

---

## Suporte

Para reportar bugs ou sugerir melhorias, abra uma issue no [repositório GitHub](https://github.com/matheusvilella/curtailment-app/issues).
