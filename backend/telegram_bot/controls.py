"""HTML renderers and inline keyboard builders for auto-reply control menus."""

import html
import math
from datetime import datetime

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .auto_reply import (
    AutoReplyOverview,
    ContactRecord,
    ControlCallbackRefs,
    format_platform_label,
    is_contact_currently_paused,
    normalize_platform,
    resolve_effective_status,
)

CONTROL_CALLBACK_PREFIX = "ctrl:"
CONTACTS_PAGE_SIZE = 6
MAX_CONTROL_MESSAGE_LENGTH = 4096
MAX_CONTROL_CALLBACK_BYTES = 64


def _assert_cb_len(data: str) -> str:
    """Validate control callback_data fits strictly inside Telegram's 64-byte limit."""
    if len(data.encode("utf-8")) > MAX_CONTROL_CALLBACK_BYTES:
        raise ValueError(
            f"control callback_data exceeds {MAX_CONTROL_CALLBACK_BYTES} bytes: {data!r}"
        )
    return data


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _truncate_plain(text: str, max_units: int, suffix: str = "…") -> str:
    if _utf16_len(text) <= max_units:
        return text
    budget = max(0, max_units - _utf16_len(suffix))
    used = 0
    out: list[str] = []
    for ch in text:
        ch_len = _utf16_len(ch)
        if used + ch_len > budget:
            break
        out.append(ch)
        used += ch_len
    return f"{''.join(out)}{suffix}"


def _esc(text: str, max_units: int = 80) -> str:
    return html.escape(_truncate_plain(text, max_units))


def _fit_html_lines(header: str, body_lines: list[str], footer: str = "") -> str:
    """Assemble HTML lines safely within Telegram's 4096 UTF-16 code-unit cap."""
    budget = max(
        100, MAX_CONTROL_MESSAGE_LENGTH - _utf16_len(header) - _utf16_len(footer) - 64
    )
    kept: list[str] = []
    used = 0
    for idx, line in enumerate(body_lines):
        extra = _utf16_len(line) + (1 if kept else 0)
        if used + extra > budget:
            remaining = len(body_lines) - idx
            kept.append(f"<i>… (+{remaining} more)</i>")
            break
        kept.append(line)
        used += extra
    body = "\n".join(kept)
    return f"{header}{body}{footer}"


def group_contacts_by_platform(
    overview: AutoReplyOverview,
) -> dict[str, list[ContactRecord]]:
    """Group contacts by normalized platform slug, including empty known platforms."""
    grouped: dict[str, list[ContactRecord]] = {
        normalize_platform(p): [] for p in sorted(overview.platform_paused)
    }
    for contact in overview.contacts:
        grouped.setdefault(contact.platform, []).append(contact)
    return dict(sorted(grouped.items()))


def render_status_view(
    overview: AutoReplyOverview,
    refs: ControlCallbackRefs,
    *,
    now: datetime | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render the ``/status`` overview card and quick-action buttons."""
    grouped = group_contacts_by_platform(overview)
    total_paused_contacts = sum(
        1 for c in overview.contacts if is_contact_currently_paused(c, now=now)
    )
    global_badge = "🔴 <b>PAUSED</b>" if overview.global_paused else "🟢 <b>ACTIVE</b>"
    header = (
        "<b>⚙️ Kifi Auto-Reply Status</b>\n"
        f"<b>Global:</b> {global_badge}\n"
        f"<b>Individually paused contacts:</b> {total_paused_contacts}\n\n"
        "<b>Platforms:</b>\n"
    )
    lines: list[str] = []
    if not grouped:
        lines.append("• <i>No platforms connected yet.</i>")
    for plat, contacts in grouped.items():
        paused_flag = overview.platform_paused.get(plat, False)
        paused_count = sum(
            1 for c in contacts if is_contact_currently_paused(c, now=now)
        )
        state_txt = "OFF" if paused_flag else "ON"
        icon = "🔴" if paused_flag else "🟢"
        extra = f"{len(contacts)} contacts"
        if paused_count:
            extra = f"{paused_count} paused / {len(contacts)}"
        lines.append(
            f"• {icon} <b>{_esc(format_platform_label(plat), 40)}</b>: {state_txt} ({extra})"
        )

    global_btn = (
        InlineKeyboardButton(
            text="▶️ Resume All", callback_data=_assert_cb_len("ctrl:gl:0")
        )
        if overview.global_paused
        else InlineKeyboardButton(
            text="⏸️ Pause All", callback_data=_assert_cb_len("ctrl:gl:1")
        )
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [global_btn],
            [
                InlineKeyboardButton(
                    text="📱 Platforms", callback_data=_assert_cb_len("ctrl:pls")
                ),
                InlineKeyboardButton(
                    text="👤 Contacts", callback_data=_assert_cb_len("ctrl:cp")
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"🔕 Paused ({total_paused_contacts})",
                    callback_data=_assert_cb_len("ctrl:pd"),
                ),
            ],
        ]
    )
    return _fit_html_lines(header, lines), keyboard


def render_platforms_view(
    overview: AutoReplyOverview,
    refs: ControlCallbackRefs,
    *,
    now: datetime | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render the ``/platforms`` inline picker list."""
    grouped = group_contacts_by_platform(overview)
    override = (
        "\n⚠️ <i>Global pause is ON — all platforms are currently overridden.</i>\n"
        if overview.global_paused
        else ""
    )
    text = (
        "<b>📱 Platforms</b>"
        f"{override}\nTap a platform to pause/resume it or browse its contacts."
    )
    rows: list[list[InlineKeyboardButton]] = []
    if not grouped:
        rows.append(
            [
                InlineKeyboardButton(
                    text="⬅️ Back", callback_data=_assert_cb_len("ctrl:st")
                )
            ]
        )
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    for plat, contacts in grouped.items():
        paused_flag = overview.platform_paused.get(plat, False)
        paused_count = sum(
            1 for c in contacts if is_contact_currently_paused(c, now=now)
        )
        icon = "🔴" if paused_flag else "🟢"
        state_txt = "OFF" if paused_flag else "ON"
        suffix = f" ({paused_count} paused)" if paused_count else f" ({len(contacts)})"
        ref = refs.get_platform_ref(overview.workspace_id, plat)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{icon} {format_platform_label(plat)} — {state_txt}{suffix}",
                    callback_data=_assert_cb_len(f"ctrl:pl:{ref}"),
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text="⬅️ Back", callback_data=_assert_cb_len("ctrl:st"))]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def render_platform_detail_view(
    overview: AutoReplyOverview,
    platform: str,
    refs: ControlCallbackRefs,
    *,
    now: datetime | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render the sub-menu for a single platform."""
    norm = normalize_platform(platform)
    label = _esc(format_platform_label(norm), 40)
    raw_label = format_platform_label(norm)
    contacts = [c for c in overview.contacts if c.platform == norm]
    paused_count = sum(1 for c in contacts if is_contact_currently_paused(c, now=now))
    is_paused = overview.platform_paused.get(norm, False)
    status_badge = "🔴 <b>OFF (Paused)</b>" if is_paused else "🟢 <b>ON (Active)</b>"
    override_note = (
        "\n⚠️ <i>Global pause is ON — replies are still blocked until /resume_all.</i>"
        if overview.global_paused
        else ""
    )
    text = (
        f"<b>📱 {label}</b>\n"
        f"<b>Platform status:</b> {status_badge}\n"
        f"<b>Contacts:</b> {len(contacts)} ({paused_count} individually paused)"
        f"{override_note}\n\n"
        "<i>Pausing or resuming this platform never overwrites individual contact settings.</i>"
    )
    ref = refs.get_platform_ref(overview.workspace_id, norm)
    toggle_btn = (
        InlineKeyboardButton(
            text=f"▶️ Resume {raw_label}",
            callback_data=_assert_cb_len(f"ctrl:pt:{ref}:0"),
        )
        if is_paused
        else InlineKeyboardButton(
            text=f"⏸️ Pause {raw_label}",
            callback_data=_assert_cb_len(f"ctrl:pt:{ref}:1"),
        )
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [toggle_btn],
            [
                InlineKeyboardButton(
                    text=f"👤 View {raw_label} Contacts",
                    callback_data=_assert_cb_len(f"ctrl:cl:{ref}:0"),
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Back", callback_data=_assert_cb_len("ctrl:pls")
                )
            ],
        ]
    )
    return text, keyboard


def render_contacts_platform_picker_view(
    overview: AutoReplyOverview,
    refs: ControlCallbackRefs,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render step 1 of ``/contacts``: pick a platform to view its contacts."""
    grouped = group_contacts_by_platform(overview)
    text = "<b>👤 Contacts</b>\nChoose a platform to manage its contacts independently:"
    rows: list[list[InlineKeyboardButton]] = []
    for plat, contacts in grouped.items():
        ref = refs.get_platform_ref(overview.workspace_id, plat)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{format_platform_label(plat)} ({len(contacts)})",
                    callback_data=_assert_cb_len(f"ctrl:cl:{ref}:0"),
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text="⬅️ Back", callback_data=_assert_cb_len("ctrl:st"))]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def render_contacts_list_view(
    overview: AutoReplyOverview,
    platform: str,
    page: int,
    refs: ControlCallbackRefs,
    *,
    now: datetime | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render paginated contacts strictly scoped to one platform."""
    norm = normalize_platform(platform)
    raw_label = format_platform_label(norm)
    label = _esc(raw_label, 40)
    plat_contacts = [c for c in overview.contacts if c.platform == norm]
    total_pages = max(1, math.ceil(len(plat_contacts) / CONTACTS_PAGE_SIZE))
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * CONTACTS_PAGE_SIZE
    slice_contacts = plat_contacts[start : start + CONTACTS_PAGE_SIZE]

    is_plat_paused = overview.platform_paused.get(norm, False)
    override_lines: list[str] = []
    if overview.global_paused:
        override_lines.append("⚠️ <b>Overridden:</b> Global pause is ON.")
    elif is_plat_paused:
        override_lines.append(f"⚠️ <b>Overridden:</b> {label} is paused.")

    header_parts = [f"<b>👤 {label} Contacts</b> (Page {safe_page + 1}/{total_pages})"]
    header_parts.extend(override_lines)
    if not slice_contacts:
        header_parts.append("\n<i>No contacts found on this platform.</i>")
    else:
        header_parts.append("<i>Tap a contact to toggle Active ↔ Paused:</i>")
    text = "\n".join(header_parts)

    rows: list[list[InlineKeyboardButton]] = []
    for contact in slice_contacts:
        decision = resolve_effective_status(
            global_paused=overview.global_paused,
            platform_paused=overview.platform_paused,
            platform=norm,
            contact=contact,
            now=now,
        )
        if contact.status == "paused_manual":
            icon = "🔴"
            suffix = ""
        elif decision.reason == "contact_paused_until":
            icon = "⏳"
            suffix = " (snoozed)"
        elif not decision.allowed:
            icon = "⚪"
            suffix = " (blocked)"
        else:
            icon = "🟢"
            suffix = ""

        name_short = _truncate_plain(contact.display_name, 28)
        cref = refs.get_contact_ref(contact.key)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{icon} {name_short}{suffix}",
                    callback_data=_assert_cb_len(f"ctrl:ct:{cref}:{safe_page}"),
                )
            ]
        )

    plat_ref = refs.get_platform_ref(overview.workspace_id, norm)
    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav_row.append(
                InlineKeyboardButton(
                    text="⬅️ Prev",
                    callback_data=_assert_cb_len(f"ctrl:cl:{plat_ref}:{safe_page - 1}"),
                )
            )
        nav_row.append(
            InlineKeyboardButton(
                text=f"{safe_page + 1}/{total_pages}",
                callback_data=_assert_cb_len("ctrl:no"),
            )
        )
        if safe_page + 1 < total_pages:
            nav_row.append(
                InlineKeyboardButton(
                    text="Next ➡️",
                    callback_data=_assert_cb_len(f"ctrl:cl:{plat_ref}:{safe_page + 1}"),
                )
            )
        rows.append(nav_row)

    toggle_plat_btn = (
        InlineKeyboardButton(
            text=f"▶️ Resume {raw_label}",
            callback_data=_assert_cb_len(f"ctrl:pt:{plat_ref}:0"),
        )
        if is_plat_paused
        else InlineKeyboardButton(
            text=f"⏸️ Pause {raw_label}",
            callback_data=_assert_cb_len(f"ctrl:pt:{plat_ref}:1"),
        )
    )
    rows.append([toggle_plat_btn])
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Platforms", callback_data=_assert_cb_len("ctrl:cp")
            )
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def render_paused_view(
    overview: AutoReplyOverview,
    refs: ControlCallbackRefs,
    *,
    now: datetime | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render ``/paused`` listing paused contacts grouped strictly by platform."""
    grouped = group_contacts_by_platform(overview)
    paused_by_plat: dict[str, list[ContactRecord]] = {
        plat: [c for c in contacts if is_contact_currently_paused(c, now=now)]
        for plat, contacts in grouped.items()
    }
    paused_by_plat = {p: cs for p, cs in paused_by_plat.items() if cs}

    header = "<b>🔕 Paused Contacts</b>\n"
    lines: list[str] = []
    if overview.global_paused:
        lines.append("⚠️ <i>Global pause is currently ON.</i>")
    paused_plats = [
        format_platform_label(p) for p, flag in overview.platform_paused.items() if flag
    ]
    if paused_plats:
        lines.append(f"⚠️ <i>Paused platforms: {_esc(', '.join(paused_plats), 120)}</i>")

    rows: list[list[InlineKeyboardButton]] = []
    if not paused_by_plat:
        lines.append("\n<i>No individually paused contacts right now.</i>")
    else:
        for plat, contacts in paused_by_plat.items():
            raw_label = format_platform_label(plat)
            lines.append(f"\n<b>{_esc(raw_label, 40)}:</b>")
            for contact in contacts:
                handle_str = f" ({_esc(contact.handle, 32)})" if contact.handle else ""
                status_tag = (
                    "snoozed" if contact.status == "paused_until" else "manual pause"
                )
                lines.append(
                    f"• {_esc(contact.display_name, 50)}{handle_str} — <i>{status_tag}</i>"
                )
                cref = refs.get_contact_ref(contact.key)
                name_short = _truncate_plain(contact.display_name, 22)
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"▶️ {raw_label}: {name_short}",
                            callback_data=_assert_cb_len(f"ctrl:pr:{cref}"),
                        )
                    ]
                )

    rows.append(
        [InlineKeyboardButton(text="⬅️ Back", callback_data=_assert_cb_len("ctrl:st"))]
    )
    return _fit_html_lines(header, lines), InlineKeyboardMarkup(inline_keyboard=rows)
