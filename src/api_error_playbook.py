"""Локальный классификатор HTTP-ошибок и генератор плана первичной диагностики."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping


_PLAYBOOK = {
    400: ("client", "Проверьте JSON-тело, обязательные поля и типы значений.", False),
    401: ("auth", "Проверьте учётные данные и срок действия токена.", False),
    403: ("permissions", "Проверьте права доступа вызывающего клиента.", False),
    404: ("resource", "Проверьте путь, версию API и идентификатор ресурса.", False),
    408: ("timeout", "Проверьте таймауты сети и безопасно повторите идемпотентный запрос.", True),
    409: ("conflict", "Получите актуальное состояние ресурса и устраните конфликт версии.", False),
    415: ("client", "Проверьте заголовок Content-Type и поддерживаемый формат тела.", False),
    422: ("validation", "Сверьте бизнес-правила и значения полей с контрактом API.", False),
    429: ("rate_limit", "Добавьте экспоненциальную задержку и повтор с ограничением попыток.", True),
}


def _status(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("HTTP-статус должен быть целым числом")
    try:
        status = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Для ошибки требуется целочисленное поле status") from error
    if status < 100 or status > 599:
        raise ValueError("HTTP-статус должен находиться в диапазоне 100–599")
    return status


def classify(status: int) -> dict[str, Any]:
    """Возвращает краткую группу, действие и признак безопасного повтора."""
    code = _status(status)
    if code in _PLAYBOOK:
        group, action, retryable = _PLAYBOOK[code]
    elif 500 <= code <= 599:
        group, action, retryable = "server", "Сохраните request ID, проверьте статус сервиса и повторите запрос позже.", True
    elif 400 <= code <= 499:
        group, action, retryable = "client", "Проверьте формат запроса, обязательные поля и контракт конечной точки.", False
    else:
        group, action, retryable = "unexpected", "Проверьте ожидаемый HTTP-статус и журнал вызова клиента.", False
    return {"group": group, "action": action, "retryable": retryable}


def analyse_error(record: Mapping[str, Any]) -> dict[str, Any]:
    """Нормализует одну запись об ошибке в локальный диагностический план."""
    if not isinstance(record, Mapping):
        raise ValueError("Каждая запись должна быть JSON-объектом")
    status = _status(record.get("status"))
    guide = classify(status)
    endpoint = str(record.get("endpoint") or "не указан")
    method = str(record.get("method") or "не указан").upper()
    request_id = record.get("request_id") or record.get("requestId") or None
    checklist = [guide["action"], "Сохраните время ошибки и безопасно обезличенный фрагмент ответа."]
    if request_id:
        checklist.append("Сопоставьте инцидент с request ID в журнале сервиса.")
    if guide["retryable"]:
        checklist.append("Повторяйте только операции, безопасные для выбранного метода и бизнес-операции.")
    return {
        "status": status,
        "method": method,
        "endpoint": endpoint,
        "request_id": str(request_id) if request_id else None,
        "group": guide["group"],
        "retryable": guide["retryable"],
        "action": guide["action"],
        "checklist": checklist,
    }


def analyse_records(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    items = [analyse_error(record) for record in records]
    groups = Counter(item["group"] for item in items)
    statuses = Counter(str(item["status"]) for item in items)
    return {
        "total": len(items),
        "retryable": sum(item["retryable"] for item in items),
        "by_group": dict(sorted(groups.items())),
        "by_status": dict(sorted(statuses.items(), key=lambda item: int(item[0]))),
        "items": items,
    }


def load_records(path: str | Path) -> list[Mapping[str, Any]]:
    source = Path(path)
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"Не удалось прочитать файл: {source}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"Некорректный JSON: строка {error.lineno}, столбец {error.colno}") from error
    if isinstance(payload, Mapping):
        payload = payload.get("errors", [payload])
    if not isinstance(payload, list):
        raise ValueError("JSON должен быть массивом ошибок либо объектом с полем errors")
    return payload


def render_markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# План диагностики API-ошибок",
        "",
        f"Обработано ошибок: **{report['total']}**. Безопасно повторяемых: **{report['retryable']}**.",
        "",
        "| Статус | Группа | Метод и путь | Повтор | Первое действие |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in report["items"]:
        retryable = "да" if item["retryable"] else "нет"
        lines.append(f"| {item['status']} | {item['group']} | `{item['method']} {item['endpoint']}` | {retryable} | {item['action']} |")
    if not report["items"]:
        lines.append("| — | — | — | — | Входной файл не содержит ошибок. |")
    lines.extend(["", "## Рекомендуемый порядок", ""])
    unique_actions = []
    for item in report["items"]:
        if item["action"] not in unique_actions:
            unique_actions.append(item["action"])
    lines.extend(f"{index}. {action}" for index, action in enumerate(unique_actions, start=1))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Локально классифицирует HTTP-ошибки API и создаёт план диагностики.")
    parser.add_argument("input", help="Путь к JSON-массиву ошибок или объекту с полем errors")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown", help="Формат отчёта")
    parser.add_argument("--output", help="Путь для сохранения отчёта; по умолчанию выводится в stdout")
    args = parser.parse_args(argv)
    try:
        report = analyse_records(load_records(args.input))
        text = render_markdown(report) if args.format == "markdown" else json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0
    except ValueError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
