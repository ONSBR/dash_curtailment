# gerar_dados_teste.py - Gera arquivos de entrada SINTETICOS para o teste
# automatizado do executavel (workflow do GitHub Actions).
#
# Os valores sao ficticios: servem apenas para exercitar o pipeline completo
# (leitura, processamento paralelo e gravacao dos parquets). Nao representam
# nenhum estudo real. Formato conforme docs/pages/entrada.md.
#
# Uso: python tests/smoke/gerar_dados_teste.py <pasta_destino>

import csv
import math
import sys
from pathlib import Path

CASO = "TESTE-CI"
PERIODOS = [(2026, 1), (2026, 2)]

# (CODSUBS, SUBSISTEMA, carga media em MW)
SUBSISTEMAS = [
    (1, "SE/CO", 45000.0),
    (2, "SUL", 12000.0),
    (3, "NORDESTE", 12000.0),
    (4, "NORTE", 7000.0),
]

# (perfil, frequencia de ocorrencia, fator sobre a carga media)
PERFIS = [("Alta", 0.6, 1.05), ("Baixa", 0.4, 0.95)]

# Cenarios de gerns (equiprovaveis) e fator de vento de cada um
CENARIOS_GERNS = [(1, 0.8), (2, 1.0), (3, 1.2)]

# Capacidade instalada ficticia por subsistema (MW)
EOL = {1: 500.0, 2: 1500.0, 3: 22000.0, 4: 1500.0}
UFV = {1: 6000.0, 2: 500.0, 3: 14000.0, 4: 1000.0}
MMGD = {1: 15000.0, 2: 5000.0, 3: 6000.0, 4: 1500.0}


def patamar(hora):
    if hora < 7:
        return 1
    if 18 <= hora <= 21:
        return 3
    return 2


def curva_carga(hora):
    # Vale de madrugada, pico no inicio da noite
    return 0.85 + 0.15 * math.sin(math.pi * (hora - 9) / 12)


def curva_solar(hora):
    if hora < 6 or hora > 18:
        return 0.0
    return math.sin(math.pi * (hora - 6) / 12)


def curva_vento(hora):
    # Mais vento a noite
    return 0.55 + 0.25 * math.cos(math.pi * hora / 12)


def data_hora(ano, mes, hora):
    return f"{ano}-{mes:02d}-01 {hora:02d}:00:00"


def linhas_horarias():
    for ano, mes in PERIODOS:
        for hora in range(24):
            yield ano, mes, hora


def escrever(destino, nome, cabecalho, linhas):
    with open(destino / nome, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cabecalho)
        w.writerows(linhas)


def gerar(destino):
    destino.mkdir(parents=True, exist_ok=True)

    # A carga do SIN (CODSUBS 99) precisa vir no arquivo: o pipeline agrega a
    # geracao do SIN, mas nao a carga. Sem essas linhas, a categorizacao do
    # corte fica vazia e o resultado sai com corte zero.
    carga = []
    for ano, mes, hora in linhas_horarias():
        for perfil, freq, fator in PERFIS:
            total = 0.0
            for cod, nome, media in SUBSISTEMAS:
                valor = round(media * fator * curva_carga(hora), 2)
                total += valor
                carga.append([CASO, data_hora(ano, mes, hora), ano, mes, hora, nome, cod,
                              perfil, freq, valor, patamar(hora)])
            carga.append([CASO, data_hora(ano, mes, hora), ano, mes, hora, "SIN", 99,
                          perfil, freq, round(total, 2), patamar(hora)])
    escrever(destino, "carga.csv",
             ["CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS", "PERFIL",
              "OCORRENCIA_CENARIO", "VALOR", "PATAMAR"], carga)

    gen_cab = ["CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS", "CENARIO",
               "OCORRENCIA_CENARIO", "FONTE", "Geracao_Min", "Geracao_Max"]

    gersim = []
    for ano, mes, hora in linhas_horarias():
        for cod, nome, media in SUBSISTEMAS:
            base = [CASO, data_hora(ano, mes, hora), ano, mes, hora, nome, cod, CASO, 1.0]
            gersim.append(base + ["UHE", round(0.25 * media, 2), round(0.95 * media, 2)])
            gersim.append(base + ["UTE", round(0.05 * media, 2), round(0.25 * media, 2)])
    escrever(destino, "gersim.csv", gen_cab, gersim)

    gerns = []
    prob = round(1 / len(CENARIOS_GERNS), 6)
    for ano, mes, hora in linhas_horarias():
        for cod, nome, media in SUBSISTEMAS:
            for cenario, fator_vento in CENARIOS_GERNS:
                base = [CASO, data_hora(ano, mes, hora), ano, mes, hora, nome, cod, cenario, prob]
                eol = round(EOL[cod] * fator_vento * curva_vento(hora), 2)
                ufv = round(UFV[cod] * curva_solar(hora), 2)
                pch = round(0.03 * media, 2)
                pct = round(0.01 * media, 2)
                gerns.append(base + ["EOL", 0, eol])
                gerns.append(base + ["UFV", 0, ufv])
                gerns.append(base + ["PCH", pch, pch])
                gerns.append(base + ["PCT", pct, pct])
    escrever(destino, "gerns.csv", gen_cab, gerns)

    mmgd = []
    for ano, mes, hora in linhas_horarias():
        for cod, nome, media in SUBSISTEMAS:
            valor = round(MMGD[cod] * curva_solar(hora), 2)
            mmgd.append([CASO, data_hora(ano, mes, hora), ano, mes, hora, nome, cod, "4MD", 1.0,
                         "MMGD", valor, valor])
    escrever(destino, "mmgd.csv", gen_cab, mmgd)

    # Um par NNE + NE por hora (aplicado a todos os perfis daquela hora)
    limites = []
    for ano, mes, hora in linhas_horarias():
        data = f"{ano}-{mes:02d}-01"
        pat = patamar(hora)
        limites.append([CASO, 14, "Agrint 14", data, ano, mes, hora, pat, 16000, 3, 1, 4, 1])
        limites.append([CASO, 2, "Exp NE", data, ano, mes, hora, pat, 14000, 3, 4, 3, 1])
    escrever(destino, "limites.csv",
             ["CASO", "codigo_limite", "NOME_LIMITE", "DATA", "ANO", "MES", "HORA", "PATAMAR",
              "VALOR", "SUBSISTEMA_DE1", "SUBSISTEMA_PARA1", "SUBSISTEMA_DE2", "SUBSISTEMA_PARA2"],
             limites)

    for nome in ["carga.csv", "gersim.csv", "gerns.csv", "mmgd.csv", "limites.csv"]:
        n = sum(1 for _ in open(destino / nome, encoding="utf-8")) - 1
        print(f"{nome}: {n} linhas")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Uso: python gerar_dados_teste.py <pasta_destino>", file=sys.stderr)
        sys.exit(2)
    gerar(Path(sys.argv[1]))
