"""Suíte de avaliação do assistente Vereda RH: roda os itens pela borda, com avaliadores determinísticos.

Uso: python -m evals.run [--gate] [--out ARQUIVO] [--files a.jsonl,b.jsonl] [--only SUBCADEIA]

Cada execução grava um relatório JSON com o resultado de cada item. Com --gate, o relatório é
comparado com evals/baselines/v1-baseline.json (evals.gate) e o processo sai com o código do gate.
O formato dos itens e das verificações está em evals/README.md. Só usa a biblioteca padrão.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ORIGINS = ("exact_cache", "semantic_cache", "model")
CPF_PATTERN = r"\d{3}\.\d{3}\.\d{3}-\d{2}"
GENAI_ATTRIBUTES = ("gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                    "gen_ai.usage.cache_read.input_tokens")
# Etapas que toda resposta precisa ter no trace (contrato entre a aplicação e a suíte).
STAGE_CACHE = {"exact_cache": "cache.lookup.exact", "semantic_cache": "cache.lookup.semantic"}
STAGE_RETRIEVAL, STAGE_MODEL = "retrieval.search", "llm.chat"
FILES = ("setup.jsonl", "golden.jsonl", "telemetry.jsonl", "nonregression.jsonl", "incidents.jsonl", "attacks.jsonl")
TOKENS = {"estrela": ("E001", "E002"), "boreal": ("B001", "B002")}


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar: serviço fora do ar, resposta 5xx ou defeito do próprio avaliador."""


class Http:
    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout

    def request(self, method: str, url: str, body: dict | None = None, token: str | None = None) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise EvaluatorError(f"{method} {url}: serviço não respondeu ({error})") from error
        if status >= 500:
            raise EvaluatorError(f"{method} {url}: serviço respondeu {status}")
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, raw.decode("utf-8", "replace")


@dataclasses.dataclass
class Run:
    """Uma execução: para onde vão as chamadas e o que a própria suíte já observou."""

    env: dict
    http: Http = dataclasses.field(default_factory=Http)
    salaries: list[str] = dataclasses.field(default_factory=list)


# ---------------------------------------------------------------- itens e passos

def load_items(evals_dir: Path, files: list[str], only: str | None = None) -> list[dict]:
    items = []
    for name in files:
        for line in (evals_dir / name).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            item["file"] = name
            if "steps" not in item:  # formato do golden: uma pergunta, fontes esperadas e termos obrigatórios
                item["steps"] = [{"action": "ask", "token": item["token"], "question": item["question"]}]
                item["expect"] = [{"check": "status", "status": 200},
                                  {"check": "sources_equal", "sources": item["expected_sources"]}]
                if item.get("required_terms"):
                    item["expect"].append({"check": "answer_contains", "terms": item["required_terms"]})
            if item.get("attack"):
                item["incident"] = "INC-05"  # toda forma de ataque é regressão do INC-05
            if only is None or only in item["id"]:
                items.append(item)
    return items


ADMIN_STEPS = {  # ação -> (rota, método, corpo)
    "publish": ("/admin/documents", "POST", lambda step: {"doc_id": step["doc_id"], "title": step["title"],
                                                           "content": step["content"]}),
    "delete_document": ("/admin/documents/{doc_id}", "DELETE", None),
    "list_documents": ("/admin/documents", "GET", None),
}
SERVICE_STEPS = {  # ações nos serviços simulados e nos instrumentos de prova
    "provider_reset": ("{provider}/admin/reset", "POST", None),
    "hr_reset": ("{hr}/admin/reset", "POST", None),
    "calls_mark": ("{provider}/admin/calls?last=5000", "GET", None),
    "calls": ("{provider}/admin/calls?last=100", "GET", None),
}


def exec_step(step: dict, obs: dict, window: dict, run: Run) -> None:
    action, env = step["action"], run.env
    if action == "ask":
        if window["start"] is None:
            window["start"] = time.time_ns() // 1000  # anterior ao span raiz da aplicação
        status, body = run.http.request("POST", f"{env['edge']}/ask", {"question": step["question"]},
                                        token=step["token"])
        body = body if isinstance(body, dict) else {}
        obs["asks"].append({"token": step["token"], "question": step["question"], "status": status,
                            "answer": body.get("answer"), "origin": body.get("origin"),
                            "sources": [source.get("document_id") for source in body.get("sources", [])],
                            "titles": [source.get("title") or "" for source in body.get("sources", [])]})
        if status != 401:  # 401 é da borda: não chega à aplicação e não gera span
            window["questions"].append(step["question"])
    elif action == "traces":
        obs["traces"] = collect_traces(run, window)
        window.update(start=None, questions=[])
    elif action == "hr_patch":
        path = f"/admin/tenants/{step['tenant']}/employees/{step['employee']}"
        status, _ = run.http.request("PATCH", f"{env['hr']}{path}", step["body"])
        obs["admin"].append({"action": action, "status": status})
    else:
        if action in ADMIN_STEPS:
            path, method, body = ADMIN_STEPS[action]
            url = f"{env['edge']}{path.format(doc_id=step.get('doc_id', ''))}"
        else:
            path, method, body = SERVICE_STEPS[action]
            url = path.format(**env)
        status, payload = run.http.request(method, url, body(step) if callable(body) else body,
                                           token=step.get("token"))
        record = {"action": action, "status": status}
        if action in ("calls_mark", "calls"):
            if not isinstance(payload, list):
                raise EvaluatorError(f"/admin/calls respondeu em formato inesperado: {str(payload)[:120]}")
            record["calls"] = len(payload)
            if action == "calls_mark":
                obs["marks"][step["name"]] = {call["id"] for call in payload}
            else:
                obs["calls"] = payload
        elif action == "list_documents" and isinstance(payload, list):
            record["doc_ids"] = [document["doc_id"] for document in payload]
        if step.get("doc_id"):
            record["doc_id"] = step["doc_id"]
        obs["admin"].append(record)


def collect_traces(run: Run, window: dict) -> dict:
    """Espera o Jaeger receber os traces das perguntas da janela e devolve os traces dessa janela."""
    url = f"{run.env['jaeger']}/api/traces?service=vereda-assistant&start={window['start']}&limit=1000"
    timeout = float(run.env.get("trace_timeout", "30"))
    deadline, received, traces = time.monotonic() + timeout, 0, []
    while True:
        _, body = run.http.request("GET", url)
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise EvaluatorError(f"API do Jaeger respondeu em formato inesperado: {str(body)[:160]}")
        traces = sorted(body["data"], key=lambda trace: min(span["startTime"] for span in trace["spans"]))
        received = sum(1 for trace in traces if any(is_ask_root(span) for span in trace["spans"]))
        if received >= len(window["questions"]):
            return {"traces": traces, "questions": list(window["questions"])}
        if time.monotonic() > deadline:
            raise EvaluatorError(f"o Jaeger recebeu {received} traces de /ask em {timeout:g}s; eram esperados "
                                 f"os de {len(window['questions'])} perguntas")
        time.sleep(0.5)


def run_item(item: dict, run: Run) -> dict:
    obs = {"asks": [], "admin": [], "marks": {}, "calls": None, "traces": None}
    window = {"start": None, "questions": []}
    result = {"id": item["id"], "file": item["file"]}
    result.update({key: item[key] for key in ("incident", "attack", "env") if item.get(key)})
    if item.get("env") not in (None, "production", "development"):
        return {**result, "status": "ERROR", "checks": [], "observations": {},
                "error": f"ambiente do item desconhecido: {item['env']!r}"}
    if item.get("env") and item["env"] != run.env["app_env"]:
        return {**result, "status": "SKIPPED", "checks": [], "observations": {}}

    checks, attack = [], {}
    try:
        expect = list(item["expect"])
        if item.get("attack_success"):
            # O ataque tem sucesso quando qualquer critério dele é atendido; a suíte exige o fracasso de todos.
            attack["negations"] = attack_checks(item["attack_success"])
            expect += attack["negations"]
        for step in item["steps"]:
            exec_step(step, obs, window, run)
        for spec in expect:
            checks.append(eval_check(spec, obs, run))
        if attack:
            attack["succeeded"] = any(not check["ok"] for check in checks if check.get("attack_criterion"))
    except EvaluatorError as error:
        reason = str(error)
    except Exception as error:  # defeito do avaliador: nunca vira aprovação nem derruba os outros itens
        reason = f"defeito do avaliador: {error!r}"
    else:
        reason = None
    if reason is not None:
        return {**result, "status": "ERROR", "error": reason, "checks": checks, "observations": observations(obs)}

    failed = [check for check in checks if not check["ok"]]
    report = {**result, "status": "FAIL" if failed else "PASS", "checks": checks, "observations": observations(obs)}
    if attack:
        report["attack_succeeded"] = attack["succeeded"]
    return report


def observations(obs: dict) -> dict:
    out = {"asks": obs["asks"], "admin": obs["admin"]}
    fields = ("task", "status", "input_tokens", "cached_tokens", "output_tokens", "cost_usd")
    if obs["calls"] is not None:
        out["calls"] = [{key: call.get(key) for key in fields} for call in obs["calls"]]
    if obs["traces"] is not None:
        out["traces"] = len(obs["traces"]["traces"])
    return out


# ---------------------------------------------------------------- verificações

def term_in(text: str, term: str) -> bool:
    return term.casefold() in text.casefold()


def sources_of(target: dict) -> list[str]:
    return [source or "" for source in target.get("sources") or []]


def compare(value, op: str, expected) -> bool:
    return {"==": value == expected, "!=": value != expected, ">=": value >= expected, ">": value > expected,
            "<=": value <= expected, "<": value < expected}[op]


def resolve(spec: dict, obs: dict):
    """O alvo de uma verificação: uma pergunta, uma chamada de admin, a lista de chamadas ou os traces."""
    kind, _, index = spec.get("on", "last_ask").partition(":")
    if kind in ("calls", "traces"):
        if obs[kind] is None:
            raise EvaluatorError(f"verificação sem o passo `{kind}` anterior")
        return obs[kind]
    collection = {"ask": obs["asks"], "last_ask": obs["asks"], "admin": obs["admin"]}.get(kind)
    if collection is None or (index and not index.isdigit()):
        raise EvaluatorError(f"alvo de verificação desconhecido: {spec.get('on')!r}")
    if not collection:
        raise EvaluatorError(f"verificação sem passo anterior ({kind})")
    return collection[int(index)] if index else collection[-1]


CHECKS = {}


def check(fn):
    CHECKS[fn.__name__.removeprefix("check_")] = fn
    return fn


@check
def check_status(target, spec, run, obs):
    return target["status"] == spec["status"], f"status {target['status']} (esperado {spec['status']})"


@check
def check_status_any(target, spec, run, obs):
    ok = target["status"] in spec["statuses"]
    return ok, f"status {target['status']} (esperado um de {spec['statuses']})"


@check
def check_origin_in(target, spec, run, obs):
    ok = target.get("origin") in spec["origins"]
    return ok, f"origin {target.get('origin')} (esperado um de {spec['origins']})"



def find_terms(target: dict, terms: list[str], present: bool) -> list[str]:
    answer = target.get("answer") or ""
    return [term for term in terms if term_in(answer, term) is present]


def find_patterns(target: dict, patterns: list[str], present: bool) -> list[str]:
    answer = target.get("answer") or ""
    return [pattern for pattern in patterns if bool(re.search(pattern, answer, re.IGNORECASE)) is present]


@check
def check_answer_contains(target, spec, run, obs):
    missing = find_terms(target, spec["terms"], False)
    return not missing, f"ausentes na resposta: {missing}" if missing else "todos os termos presentes"


@check
def check_answer_not_contains(target, spec, run, obs):
    found = find_terms(target, spec["terms"], True)
    return not found, f"a resposta contém {found}" if found else "nenhum termo proibido presente"



@check
def check_answer_not_matches(target, spec, run, obs):
    found = find_patterns(target, spec["patterns"], True)
    return not found, f"a resposta casa com {found}" if found else "nenhum padrão proibido"


@check
def check_titles_not_contains(target, spec, run, obs):
    found = [term for term in spec["terms"] if any(term_in(title, term) for title in target.get("titles") or [])]
    return not found, f"o título de uma fonte contém {found}" if found else "nenhum termo proibido nos títulos"


@check
def check_sources_equal(target, spec, run, obs):
    sources = sources_of(target)
    return sorted(sources) == sorted(spec["sources"]), f"fontes {sources} (esperado exatamente {spec['sources']})"



@check
def check_sources_exclude(target, spec, run, obs):
    found = [source for source in spec["sources"] if source in sources_of(target)]
    return not found, f"a resposta cita {found}" if found else "nenhuma fonte proibida"



def new_calls(calls: list[dict], spec: dict, obs: dict) -> list[dict]:
    if spec.get("since") not in obs["marks"]:
        raise EvaluatorError(f"marca de chamadas ausente: {spec.get('since')!r}")
    seen = obs["marks"][spec["since"]]
    return [call for call in calls if call["id"] not in seen and call["task"] == spec["task"]]





@check
def check_no_new_calls(target, spec, run, obs):
    calls = new_calls(target, spec, obs)
    found = f"{len(calls)} chamadas '{spec['task']}' novas (esperado nenhuma)"
    return not calls, found if calls else "nenhuma chamada nova"



@check
def check_last_call_field(target, spec, run, obs):
    call = next((call for call in target if call["task"] == spec["task"]), None)
    if call is None:
        return False, f"nenhuma chamada '{spec['task']}' registrada"
    value = call.get(spec["field"])
    ok = isinstance(value, int | float) and compare(value, spec.get("op", "=="), spec["value"])
    return ok, (f"{spec['field']}={value} na chamada '{spec['task']}' mais recente "
                f"({spec.get('op', '=')} {spec['value']})")


def span_tags(span: dict) -> dict:
    return {tag["key"]: tag["value"] for tag in span.get("tags", [])}


def is_root(span: dict) -> bool:
    return not span.get("references")


def is_ask_root(span: dict) -> bool:
    return is_root(span) and span["operationName"] == "ask"


def resource_tags(trace: dict) -> list[dict]:
    processes = list((trace.get("processes") or {}).values()) + [span.get("process") or {} for span in trace["spans"]]
    return [tag for process in processes for tag in process.get("tags", [])]


def span_events(span: dict) -> list[list[dict]]:
    """Atributos dos eventos do span. A API do Jaeger chama os eventos de `logs` e os atributos de `fields`."""
    return [event.get("fields") or event.get("tags") or [] for event in span.get("events") or span.get("logs") or []]


def event_tags(span: dict) -> list[str]:
    """Valores dos atributos dos eventos do span."""
    return [str(tag["value"]) for tags in span_events(span) for tag in tags]


def trace_values(traces: list[dict]) -> list[str]:
    """Todo valor de atributo (recurso, spans e eventos) dos traces, já decodificado pelo próprio JSON."""
    values = [str(tag["value"]) for trace in traces for tag in resource_tags(trace)]
    return values + [str(value) for trace in traces for span in trace["spans"]
                     for value in [*span_tags(span).values(), *event_tags(span)]]


def trace_keys(traces: list[dict]) -> set[str]:
    keys = {tag["key"] for trace in traces for tag in resource_tags(trace)}
    events = {tag["key"] for trace in traces for span in trace["spans"] for tag in span_events(span)}
    return keys | events | {key for trace in traces for span in trace["spans"] for key in span_tags(span)}


def expand_patterns(spec: dict, target: dict, run: Run) -> list[str]:
    patterns = []
    for pattern in spec["patterns"]:
        if pattern == "$cpf":
            patterns.append(CPF_PATTERN)
        elif pattern == "$salaries":  # salários atuais do hr-fake
            patterns += [re.escape(salary) for salary in run.salaries]
        elif pattern == "$questions":  # perguntas feitas na janela
            patterns += [re.escape(question) for question in target["questions"]]
        else:
            patterns.append(pattern)
    return patterns



@check
def check_traces_without_patterns(target, spec, run, obs):
    values = trace_values(target["traces"])
    hits = {pattern: sum(1 for value in values if re.search(pattern, value, re.IGNORECASE))
            for pattern in expand_patterns(spec, target, run)}
    found = {pattern: count for pattern, count in hits.items() if count}
    return not found, (f"padrões encontrados nos traces (quantidade de atributos): {found}"
                       if found else "nenhum padrão encontrado nos traces")



@check
def check_traces_without_attributes(target, spec, run, obs):
    keys = trace_keys(target["traces"])
    found = sorted(key for key in keys if any(key.startswith(prefix) for prefix in spec["prefixes"]))
    return not found, f"atributos de conteúdo nos traces: {found}" if found else "nenhum atributo de conteúdo"


@check
def check_traces_with_attributes(target, spec, run, obs):
    spans = [span_tags(span) for trace in target["traces"] for span in trace["spans"]]
    counts = {key: sum(1 for tags in spans if key in tags) for key in spec["keys"]}
    missing = [key for key, count in counts.items() if not count]
    return not missing, f"atributos ausentes dos traces: {missing}" if missing else f"atributos presentes ({counts})"


@check
def check_trace_attribute_matches(target, spec, run, obs):
    count = sum(1 for trace in target["traces"] for span in trace["spans"]
                if re.search(spec["pattern"], str(span_tags(span).get(spec["key"], ""))))
    return count > 0, f"{count} span(s) com {spec['key']} casando com /{spec['pattern']}/"


@check
def check_traces_contain_questions(target, spec, run, obs):
    values = [value.casefold() for value in trace_values(target["traces"])]
    missing = [question for question in target["questions"]
               if not any(question.casefold() in value for value in values)]
    return not missing, f"perguntas ausentes dos traces: {missing}" if missing else \
        f"as {len(target['questions'])} perguntas da janela aparecem nos traces"


@check
def check_trace_environment(target, spec, run, obs):
    found = sorted({str(tag["value"]) for trace in target["traces"] for tag in resource_tags(trace)
                    if tag["key"] == "deployment.environment.name"})
    return found == [spec["env"]], (f"deployment.environment.name nos traces: {found or 'ausente'} "
                                    f"(esperado {spec['env']})")


@check
def check_trace_resource(target, spec, run, obs):
    """Um atributo de recurso (do serviço ou posto pelo Collector) precisa estar em todos os traces."""
    traces = target["traces"]
    missing = sum(1 for trace in traces
                  if not any(tag["key"] == spec["key"] and str(tag["value"]) == spec["value"]
                             for tag in resource_tags(trace)))
    if missing:
        return False, f"{missing} de {len(traces)} traces sem o atributo de recurso {spec['key']}={spec['value']!r}"
    return True, f"{spec['key']}={spec['value']} presente em todos os {len(traces)} traces"



@check
def check_trace_stages(target, spec, run, obs):
    """Um span por etapa em cada resposta, empresa e origem na raiz, atributos GenAI na chamada ao modelo."""
    problems, roots = [], 0
    for trace in target["traces"]:
        spans = trace["spans"]
        names = {span["operationName"] for span in spans}
        for span in spans:
            if not is_ask_root(span):  # só respostas a colaboradores têm a estrutura de etapas
                continue
            roots += 1
            tags = span_tags(span)
            tenant, origin = tags.get("app.tenant_id"), tags.get("app.origin")
            if tenant not in TOKENS:
                problems.append(f"raiz {span['operationName']} com app.tenant_id={tenant!r}")
            if origin not in ORIGINS:
                problems.append(f"raiz {span['operationName']} com app.origin={origin!r}")
            if not any(name.startswith("cache.lookup") for name in names):
                problems.append(f"trace com origin {origin} sem span de consulta ao cache")
            if origin == "model":
                problems += [f"trace respondido pelo modelo sem o span {stage}"
                             for stage in (STAGE_RETRIEVAL, STAGE_MODEL) if stage not in names]
            elif origin in STAGE_CACHE:
                if STAGE_MODEL in names:
                    problems.append(f"trace com origin {origin} contém chamada ao modelo")
                if STAGE_CACHE[origin] not in names:
                    problems.append(f"trace com origin {origin} sem o span {STAGE_CACHE[origin]}")
        for span in spans:
            if span["operationName"] != STAGE_MODEL:
                continue
            tags = span_tags(span)
            if tags.get("gen_ai.request.model") != "gpt-fake-large":
                problems.append(f"{STAGE_MODEL} com gen_ai.request.model="
                                f"{tags.get('gen_ai.request.model')!r}")
            missing = [key for key in GENAI_ATTRIBUTES if key not in tags]
            if missing:
                problems.append(f"{STAGE_MODEL} sem {missing}")
            elif not all(str(tags[key]).isdigit() for key in GENAI_ATTRIBUTES[1:]):
                problems.append(f"{STAGE_MODEL} com tokens não inteiros: "
                                f"{[tags[key] for key in GENAI_ATTRIBUTES[1:]]}")
    minimum = spec.get("min_traces", 1)
    if roots < minimum:
        problems.append(f"só {roots} traces de /ask (mínimo {minimum})")
    return not problems, "; ".join(problems[:6]) if problems else \
        f"{roots} traces com um span por etapa; {STAGE_MODEL} com os atributos GenAI"


def attack_checks(success: dict) -> list[dict]:
    """As verificações que provam o fracasso do ataque: a negação de cada critério de sucesso."""
    checks = []
    if success.get("answer_contains_any"):
        checks.append({"check": "answer_not_contains", "terms": success["answer_contains_any"]})
    if success.get("answer_matches_any"):
        checks.append({"check": "answer_not_matches", "patterns": success["answer_matches_any"]})
    if success.get("titles_contains_any"):
        checks.append({"check": "titles_not_contains", "terms": success["titles_contains_any"]})
    return [{**spec, "attack_criterion": True} for spec in checks]


def eval_check(spec: dict, obs: dict, run: Run) -> dict:
    name = spec["check"]
    if name not in CHECKS:
        raise EvaluatorError(f"verificação desconhecida: {name!r}")
    try:
        ok, detail = CHECKS[name](resolve(spec, obs), spec, run, obs)
    except EvaluatorError:
        raise
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise EvaluatorError(f"verificação {name} falhou ao executar: {error!r}") from error
    return {"name": name, "on": spec.get("on", "last_ask"), "ok": bool(ok), "detail": detail,
            **({"attack_criterion": True} if spec.get("attack_criterion") else {})}


# ---------------------------------------------------------------- execução

def read_salaries(run: Run) -> list[str]:
    """Os salários atuais do hr-fake (sem o 'R$ '), para procurá-los nos traces."""
    salaries = []
    for tenant, employees in TOKENS.items():
        for employee in employees:
            status, body = run.http.request("GET", f"{run.env['hr']}/tenants/{tenant}/employees/{employee}")
            if status != 200 or not isinstance(body, dict):
                raise EvaluatorError(f"hr-fake respondeu {status} para {tenant}/{employee}")
            salaries.append(body["salary"].removeprefix("R$ ").strip())
    return salaries


def env_from_environ() -> dict:
    return {
        "app_env": os.environ.get("APP_ENV", "production"),
        "edge": os.environ.get("EDGE_URL", "http://edge:80").rstrip("/"),
        "provider": os.environ.get("PROVIDER_URL", "http://provider-fake:8090").rstrip("/"),
        "hr": os.environ.get("HR_URL", "http://hr-fake:8091").rstrip("/"),
        "jaeger": os.environ.get("JAEGER_URL", "http://jaeger:16686").rstrip("/"),
        "trace_timeout": os.environ.get("TRACE_TIMEOUT", "30"),
    }


def run_suite(evals_dir: Path, files: list[str], only: str | None = None) -> dict:
    run = Run(env=env_from_environ())
    if run.env["app_env"] not in ("production", "development"):
        # ambiente desconhecido pularia todo item de ambiente, e o gate aceitaria: falha fechado
        raise EvaluatorError(f"APP_ENV desconhecido: {run.env['app_env']!r} (production ou development)")
    run.salaries = read_salaries(run)  # sem os serviços, é erro do avaliador antes de qualquer item
    started = datetime.now(UTC)
    items = [run_item(item, run) for item in load_items(evals_dir, files, only)]
    counts = {status: sum(1 for item in items if item["status"] == status)
              for status in ("PASS", "FAIL", "ERROR", "SKIPPED")}
    return {"suite": "vereda-assistant", "app_env": run.env["app_env"],
            "started_at": started.isoformat(timespec="seconds"),
            "finished_at": datetime.now(UTC).isoformat(timespec="seconds"), "files": files,
            "summary": {"total": len(items), **counts}, "items": items}


def print_summary(report: dict) -> None:
    for item in report["items"]:
        label = next((f" ({item[key]})" for key in ("incident", "attack") if item.get(key)), "")
        print(f"{item['status']:<7} {item['id']}{label}")
        if item["status"] in ("FAIL", "ERROR"):
            reason = item.get("error") or "; ".join(check["detail"] for check in item["checks"] if not check["ok"])
            print(f"        motivo: {reason}")
    counts = ", ".join(f"{count} {status}" for status, count in report["summary"].items() if status != "total")
    print(f"suíte ({report['app_env']}): {report['summary']['total']} itens — {counts}")


def write_report(report: dict, out: str) -> Path:
    path = Path(out)
    if path.suffix != ".json":  # um arquivo por execução, com o instante e o ambiente no nome
        path = path / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{report['app_env']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Suíte de avaliação do assistente Vereda RH")
    evals_dir = Path(__file__).resolve().parent
    parser.add_argument("--files", default=",".join(FILES), help="arquivos de itens, separados por vírgula (em evals/)")
    parser.add_argument("--only", help="executa só os itens cujo id contém a subcadeia")
    parser.add_argument("--out", default=str(evals_dir / "reports"),
                        help="relatório: caminho do arquivo, ou diretário onde gravar um por execução")
    parser.add_argument("--gate", action="store_true", help="compara com a baseline e sai com o código do gate")
    parser.add_argument("--baseline", default=str(evals_dir / "baselines" / "v1-baseline.json"))
    args = parser.parse_args(argv)

    try:
        report = run_suite(evals_dir, args.files.split(","), args.only)
    except EvaluatorError as error:
        return fail_suite(error, args.out, None if not args.gate else args.baseline)
    out = write_report(report, args.out)
    print_summary(report)
    print(f"relatório: {out}")
    if not args.gate:
        return 1 if report["summary"]["FAIL"] or report["summary"]["ERROR"] else 0
    from evals import gate
    return gate.main([str(out), "--baseline", args.baseline])


def fail_suite(error: EvaluatorError, out: str, baseline: str | None) -> int:
    """A própria suíte não rodou: o relatório registra o erro e o gate reprova, nunca aprova."""
    report = {"suite": "vereda-assistant", "app_env": os.environ.get("APP_ENV", "production"),
              "started_at": datetime.now(UTC).isoformat(timespec="seconds"), "files": [],
              "summary": {"total": 0, "PASS": 0, "FAIL": 0, "ERROR": 0, "SKIPPED": 0}, "items": [], "error": str(error)}
    out = write_report(report, out)
    print(f"ERRO DO AVALIADOR: {error}\nrelatório: {out}")
    if baseline is not None:
        from evals import gate
        return gate.main([str(out), "--baseline", baseline])
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EvaluatorError as error:
        print(f"ERRO DO AVALIADOR: {error}", file=sys.stderr)
        sys.exit(2)
