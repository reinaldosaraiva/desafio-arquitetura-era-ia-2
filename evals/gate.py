"""Gate de qualidade: compara item a item o relatório de uma execução com a baseline versionada.

Uso: python -m evals.gate RELATÓRIO [--baseline evals/baselines/v1-baseline.json]

O gate reprova (saída 1) quando: um item que passava na baseline falha agora; um item de incidente ou
um ataque falha agora; um item novo, sem estado na baseline, não passa; um item da baseline some da
suíte; ou um avaliador não consegue executar (ERROR). Um avaliador quebrado nunca conta como aprovado.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASELINE = Path(__file__).resolve().parent / "baselines" / "v1-baseline.json"


def verdict(now: dict, base: dict | None, app_env: str) -> tuple[bool, str]:
    """(aprovado, motivo) de um item nesta versão, dado o estado dele na baseline."""
    status = now["status"]
    if status == "ERROR":
        return False, "erro do avaliador"
    if status == "SKIPPED":
        # pulado só vale para item de ambiente conhecido, fora do ambiente dele
        if now.get("env") in ("production", "development") and now["env"] != app_env:
            return True, f"só roda em {now['env']}"
        return False, "item pulado sem justificativa de ambiente"
    if status == "PASS":
        return True, ""
    if base is None:
        return False, "item sem estado na baseline precisa passar"
    # a marcação vale também se alguém a tirar do item: o que era incidente continua sendo
    if base["status"] == "FAIL" and not (tagged(now) or tagged(base)):
        return True, "sem incidente nem ataque, e já falhava na baseline"
    label = (now.get("incident") or base.get("incident") or "ataque") if base["status"] == "FAIL" else ""
    return False, f"{label} voltou a falhar" if label else "regressão"


def tagged(item: dict) -> bool:
    return bool(item.get("incident") or item.get("attack"))


def label_of(item: dict) -> str:
    return next((item[key] for key in ("incident", "attack") if item.get(key)), "")


def reason_of(now: dict) -> str:
    if now.get("error"):
        return f"erro do avaliador: {now['error']}"
    return "; ".join(check["detail"] for check in now.get("checks", []) if not check["ok"])


def compare(report: dict, baseline: dict | None) -> list[dict]:
    base_items = {item["id"]: item for item in (baseline or {}).get("items", [])}
    rows = []
    for now in report.get("items", []):
        base = base_items.pop(now["id"], None)
        ok, why = verdict(now, base, report.get("app_env", "production"))
        # item sem incidente que já falhava na baseline e continua falhando: não reprova, mas é mostrado
        tolerated = (ok and now["status"] == "FAIL" and base is not None and base["status"] == "FAIL"
                     and not (tagged(now) or tagged(base)))
        kind = "PASS" if ok and not tolerated else "AVISO" if tolerated else "FAIL"
        rows.append({"id": now["id"], "label": label_of(now) or label_of(base or {}),
                     "baseline": base["status"] if base else "—",
                     "now": now["status"], "kind": kind, "why": "" if kind == "PASS" else why,
                     "reason": reason_of(now) if kind != "PASS" else ""})
    for missing, base in base_items.items():
        rows.append({"id": missing, "label": label_of(base), "baseline": base["status"], "now": "AUSENTE",
                     "kind": "FAIL", "why": "item da baseline ausente desta execução da suíte", "reason": ""})
    return rows


def print_rows(rows: list[dict]) -> None:
    for row in rows:
        label = f" ({row['label']})" if row["label"] else ""
        print(f"{row['kind']:<6} {row['id']}{label}  baseline: {row['baseline']}  agora: {row['now']}")
        if row["kind"] != "PASS":
            print(f"     motivo: {row['reason'] or row['why']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gate por comparação pareada com a baseline")
    parser.add_argument("report", help="relatório JSON de uma execução da suíte")
    parser.add_argument("--baseline", default=str(BASELINE), help="relatório da baseline versionada")
    args = parser.parse_args(argv)

    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    try:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"gate: REPROVADO (a baseline {args.baseline} não pôde ser lida: {error})")
        return 1
    rows = compare(report, baseline)
    if report.get("error"):  # a própria suíte não rodou
        rows.insert(0, {"id": "suíte", "label": "", "baseline": "—", "now": "ERRO", "kind": "FAIL",
                        "why": "", "reason": f"erro do avaliador: {report['error']}"})
    print_rows(rows)
    failed = sum(1 for row in rows if row["kind"] == "FAIL")
    warnings = sum(1 for row in rows if row["kind"] == "AVISO")
    detail = f"; {warnings} aviso(s) de itens sem incidente que já falhavam na baseline" if warnings else ""
    if failed:
        print(f"gate: REPROVADO ({failed} de {len(rows)} itens reprovando{detail})")
        return 1
    print(f"gate: APROVADO ({len(rows)} itens{detail})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
