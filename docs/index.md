# Curtailment - Balanco de Demanda

**Versão:** 1.0  
**Data:** 01/09/2026

Ferramenta para prospecção de curtailment de fontes renováveis no Sistema Interligado Nacional (SIN).

---

## Introdução

Com a crescente expansão da capacidade instalada de fontes eólicas e fotovoltaicas no SIN, o corte de geração renovável (curtailment) tornou-se frequente tanto pelo desequilíbrio carga-geração quanto pelas restrições de fluxo na rede básica.

Esta ferramenta foi desenvolvida para:

- **Prospectar** o curtailment horário probabilístico para horizontes de médio prazo
- **Categorizar** o corte entre energético e por confiabilidade
- **Quantificar** o impacto por fonte (EOL/UFV) e por subsistema
- **Visualizar** os resultados através de interface gráfica interativa

---

## Navegação

- [Metodologia](pages/metodologia.md) - Lógica de cálculo do curtailment
- [Arquivos de Entrada](pages/entrada.md) - Formato e estrutura dos dados de entrada
- [Arquivos de Saída](pages/saida.md) - Estrutura hierárquica dos resultados
- [Interface](pages/interface.md) - Guia de uso da aplicação Streamlit
- [Limitações](pages/limitacoes.md) - Restrições conhecidas e considerações

---

## Links Úteis

- [Repositório GitHub](https://github.com/matheusvilella/curtailment-app)
- [REN ANEEL 1030/2022](https://www2.aneel.gov.br/cedoc/ren20221030.pdf)
- [REN ANEEL 1073/2023](https://www2.aneel.gov.br/cedoc/ren20231073.pdf)
