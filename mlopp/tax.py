"""Alíquota efetiva do Simples Nacional (LC 123/2006, redação LC 155/2016).

Alíquota efetiva = (RBT12 × alíquota nominal − parcela a deduzir) / RBT12
RBT12 = receita bruta dos 12 meses anteriores ao período de apuração.
"""
from __future__ import annotations

# (limite superior RBT12, alíquota nominal, parcela a deduzir)
ANEXOS = {
    "I": [  # Comércio
        (180_000.00, 0.040, 0.00),
        (360_000.00, 0.073, 5_940.00),
        (720_000.00, 0.095, 13_860.00),
        (1_800_000.00, 0.107, 22_500.00),
        (3_600_000.00, 0.143, 87_300.00),
        (4_800_000.00, 0.190, 378_000.00),
    ],
    "II": [  # Indústria
        (180_000.00, 0.045, 0.00),
        (360_000.00, 0.078, 5_940.00),
        (720_000.00, 0.100, 13_860.00),
        (1_800_000.00, 0.112, 22_500.00),
        (3_600_000.00, 0.147, 85_500.00),
        (4_800_000.00, 0.300, 720_000.00),
    ],
}


def rbt12(monthly_revenue: list[float]) -> float:
    """Soma dos últimos 12 meses (usa os 12 mais recentes se vierem mais)."""
    vals = [float(v) for v in monthly_revenue if v is not None]
    return sum(vals[-12:])


def simples_effective_rate(rbt12_value: float, anexo: str = "I") -> dict:
    table = ANEXOS[anexo]
    if rbt12_value <= 0:
        lim, nominal, ded = table[0]
        return {"faixa": 1, "nominal": nominal, "deduzir": ded, "efetiva": nominal, "aviso": None}
    for i, (lim, nominal, ded) in enumerate(table, start=1):
        if rbt12_value <= lim:
            eff = (rbt12_value * nominal - ded) / rbt12_value
            aviso = None
            if i == 6:
                aviso = ("Acima de R$ 3,6 mi o ICMS sai do DAS e é recolhido à parte; "
                         "some o ICMS à alíquota efetiva.")
            return {"faixa": i, "nominal": nominal, "deduzir": ded, "efetiva": eff, "aviso": aviso}
    return {"faixa": None, "nominal": None, "deduzir": None, "efetiva": None,
            "aviso": "RBT12 acima de R$ 4,8 mi: fora do Simples Nacional."}
