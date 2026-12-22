"""Small, paged local view. No projections to remote consumers."""
from .overview import REASONS

STAGES = {"approval":"Ожидает подтверждения", "sending":"Ожидает ответа X4",
          "loading":"На погрузке", "aboard":"Груз на борту", "transit":"В пути к получателю",
          "unloading":"У причала, ожидаем выгрузку"}
STATUS = {"active":"В работе", "paused":"На паузе", "review":"Нужна сверка с игрой",
          "blocked":"Остановлено", "completed":"Цель достигнута",
          "stopped":"Сопровождение завершено", "interrupted":"Сеанс завершён"}
PROBLEMS = {**REASONS, "warehouse":"Ожидает завершения обмена на складе",
            "changed":"Изменились условия перевозки. Пересчитываем.",
            "demand":"Не удалось уточнить потребность модуля. Проверьте производство.",
            "station_access":"Нужен доступ к данным станций",
            "incoming":"Груз уже распределён", "exchange":"Нет доступного обмена для корабля и товара",
            "unavailable":"Нет адресных данных или корабль недоступен"}
NOTICES = {"busy":"Ожидаем решения по открытому приказу.",
           "denied":"Вы отклонили приказ. Новых предложений не будет до возобновления задания.",
           "x4_disconnected":"Планирование приостановлено до восстановления связи.",
           "queue_full":"В очереди Marvin нет места. Завершите ожидающие операции.",
           "permission_denied":"Проверьте доступ к управлению и перевозкам.",
           "cancelled":"Приказ отклонён или отменён. Для нового расчёта возобновите задание.",
           "expired_plan":"Время подтверждения истекло. Можно запросить новый расчёт.",
           "stale_target":"Условия изменились. Возобновите задание для пересчёта.",
           "x4_exchange":"X4 больше не предлагает этот обмен.",
           "x4_stock":"На складе изменился доступный запас.",
           "x4_capacity":"Изменилась вместимость.",
           "x4_unavailable":"Подготовка недоступна. Проверьте очередь и связь с игрой.",
           "x4_refused":"X4 отклонила приказ. Проверьте доступность обмена."}


def group(job):
    if job.closed:
        return 3
    if job.state in ("blocked", "review"):
        return 2
    if job.trips and any(k in job.problems and job.problems[k] not in ("incoming", "warehouse") for k in job.trips):
        return 2
    if job.trips:
        return 0
    if job.state == "active" and all(job.problems.get(k) for k in job.route.ship_ids):
        return 2
    return 1


def card(job, expanded):
    goal = job.route
    detail = f"{job.names[goal.station_id]} → {job.names[goal.destination_station_id]}"
    lines = []
    for ship, trip in job.trips.items():
        phase = STAGES[trip.stage]
        if trip.stage == "approval":
            phase += " · " + ("погрузка" if trip.loading else "выгрузка")
        if job.closed or job.state == "review":
            phase = "Последний этап · " + phase
        lines.append(f"{job.names[ship]}   ·   {phase}   ·   {trip.amount} ед.")
    problems = [job.names[k] + " · " + PROBLEMS[v] for k, v in job.problems.items() if v != "incoming"]
    if job.closed:
        problems = []
    reason = NOTICES.get(job.reason, job.reason)
    if not reason and problems and job.state == "active":
        reason = "Пересчёт по свежим данным выполняется автоматически."
    history = []
    if expanded:
        for record in job.history:
            history.append(dict(at=record.at, text=NOTICES.get(record.message, record.message),
                                operation=record.operation, order=record.order))
    return dict(id=job.id, session=job.session, title=job.names[goal.ware_id], detail=detail,
                state=job.state, label=STATUS[job.state], closed=job.closed, reason=reason,
                pending=job.state != "review" and any(t.stage in ("approval","sending") for t in job.trips.values()),
                current=job.current, target=goal.target_stock, keep=goal.keep, delivered=job.delivered,
                batch=bool(goal.module_id), shortfall=job.shortfall,
                priority=job.priority, legs=lines if expanded else lines[:3], count=len(lines),
                problems=problems if expanded else problems[:2], history=history,
                ships=[job.names[k] for k in goal.ship_ids] if expanded else [])


def board(jobs, fields, hint, blocked):
    groups = [[], [], [], []]
    for job in jobs:
        groups[group(job)].append(job)
    selected = fields.get("deliveries", 0)
    if type(selected) is not int or selected not in range(4):
        selected = 0
    rows = groups[selected]
    if selected == 3:
        rows.reverse()
    else:
        rows.sort(key=lambda job: -job.priority)
    page = fields.get("delivery_page", 0)
    pages = max(1, (len(rows)+5)//6)
    page = min(pages-1, max(0, page)) if type(page) is int else 0
    subset = rows[page*6:page*6+6]
    return dict(hint=hint, status=NOTICES.get(blocked, "") if any(not j.closed for j in jobs) else "",
                counts=list(map(len, groups)), selected=selected, page=page, pages=pages,
                items=[card(j, j.id == fields.get("delivery_id")) for j in subset])
