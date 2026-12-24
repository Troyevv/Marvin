"""An older briefing task can omit the server card. Use only its edition-time measurements."""

from datetime import UTC, datetime

from .contracts import Card

LABELS = {"active": "Работает", "inactive": "Остановлена", "failed": "Сбой", "not_ready": "Не готов",
          "ready": "Готов", "unknown": "Нет данных", "not_configured": "Не настроен",
          "planned": "Штатное отключение", "offline": "Нет связи", "online": "В сети"}
METRICS = {"cpu": "Процессор", "ram": "Память", "disk": "Диск", "temperature": "Температура"}


def measured_card(snapshot):
    facts = snapshot.facts
    issues = [r.target for r in facts.readings if r.state in {"failed", "not_ready", "offline"}]
    services = [r for r in facts.readings if r.target != "n8n" and len(r.target) != 36]
    n8n = next((r for r in facts.readings if r.target == "n8n"), None)
    summary = []
    if services:
        summary.append(f"Работают {sum(r.state == 'active' for r in services)} из {len(services)} служб.")
    if n8n:
        summary.append("n8n · " + LABELS[n8n.state].lower() + ".")
    if snapshot.last_report_title:
        summary.append("Последняя находка Dot · " + snapshot.last_report_title)
    metrics = [dict(label=label, value=round(value, 1), unit="°C" if key == "temperature" else "%")
               for key, label in METRICS.items() if (value := getattr(facts, key)) is not None]
    blocks = [dict(type="metrics", items=metrics)] if metrics else []
    if facts.readings:
        blocks.append(dict(type="table", columns=["Источник", "Состояние"], rows=[
            [("ПК · " + r.target[:8]) if len(r.target) == 36 else r.target, LABELS[r.state]] for r in facts.readings]))
    return Card(category="server", source_revision=snapshot.revision,
                title="Требуют внимания · " + str(len(issues)) if issues else "Состояние сервера",
                text=" ".join(summary) or "Загрузка и доступность по данным Marvin Server.",
                provenance="Marvin Server", observed_at=datetime.fromtimestamp(facts.observed, UTC),
                severity="warning" if issues else "info", availability="last_known" if snapshot.stale else "available",
                fresh_for_seconds=120, rich_response=dict(version=1, blocks=blocks)).model_dump(mode="json")
