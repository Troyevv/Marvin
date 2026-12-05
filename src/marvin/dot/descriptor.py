from marvin.core.contract import Manifest, Permission
from .schema import SCHEMA

DESCRIPTOR = Manifest("dot", 1, ("events", "briefings", "vision_probe"), schema=SCHEMA, provider="marvin.dot.module",
    default_enabled=False, preserve_grants_on_disable=True, permissions=(
        Permission("dot_discovery", "Раскрывать выбранные проекты Dot и сохранять находки исследований", "disclose"),
        Permission("dot_proactive", "Передавать выбранные значимые события в Dot", "disclose"),
        Permission("dot_delegate", "Передавать разрешённые факты событий из Dot в Codex", "delegate"),
        Permission("dot_read", "Читать разрешённые агрегаты", "read"),
        Permission("dot_briefing_read", "Читать опубликованные карточки разрешённых категорий", "disclose"),
        Permission("dot_publish", "Публиковать брифинги", "write"),
        Permission("dot_notify", "Доставлять фоновые уведомления", "notify"),
        Permission("dot_events", "Подписка на локальные запросы и ответы", "disclose"),
        Permission("dot_image", "Передавать один тестовый PNG по согласию", "capture"),
    ), ui=("Dot", "Персональный фоновый ассистент", "Брифинги, запросы и разрешённые события с этого устройства", "DOT", "dot-companion"))
