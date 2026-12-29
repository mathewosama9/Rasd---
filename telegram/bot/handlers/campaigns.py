"""The user's searches: paged list, card with live progress, and actions (also used by worker notifications)."""
import math

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.formatting import campaign_card, campaigns_list, repeatable, schedules_list
from bot.handlers.leads import show_leads
from bot.i18n import t
from bot.keyboards.menus import MORE_CHOICES, balance_kb, campaign_kb, campaigns_kb, main_menu, more_kb, schedules_kb
from bot.services.api import ApiError, BackendClient
from bot.ui import show

router = Router(name="campaigns")
PAGE_SIZE = 6


async def show_campaigns(event: Message | CallbackQuery, lang: str, api: BackendClient, page: int = 1) -> None:
    data = await api.campaigns(event.from_user.id, page=page, page_size=PAGE_SIZE)
    if not data["items"]:
        await show(event, t("no_campaigns", lang), main_menu(lang))
        return
    pages = max(1, math.ceil(data["total"] / PAGE_SIZE))
    await show(event, campaigns_list(data["items"], data["total"], lang), campaigns_kb(data["items"], page, pages, lang))


@router.message(Command("campaigns"))
async def campaigns_cmd(message: Message, lang: str, api: BackendClient, me: dict) -> None:
    await show_campaigns(message, lang, api)


@router.callback_query(F.data == "m:mine")
async def mine_cb(cb: CallbackQuery, lang: str, api: BackendClient) -> None:
    await show_campaigns(cb, lang, api)
    await cb.answer()


@router.callback_query(F.data.startswith("c:list:"))
async def list_cb(cb: CallbackQuery, lang: str, api: BackendClient) -> None:
    await show_campaigns(cb, lang, api, page=max(1, int(cb.data.split(":")[2])))
    await cb.answer()


@router.callback_query(F.data.startswith("c:"))
async def campaign_action(cb: CallbackQuery, state: FSMContext, lang: str, api: BackendClient) -> None:
    _, action, cid = cb.data.split(":", 2)
    uid = cb.from_user.id
    meta = await api.meta()
    if action in ("pause", "cancel", "resume", "retry"):
        c = await api.action(uid, cid, action)
        await show(cb, campaign_card(c, lang, meta), campaign_kb(cid, c["status"], lang, repeatable(c)))
        await cb.answer(t("done_action", lang))
    elif action in ("view", "prog"):
        c = await api.campaign(uid, cid)
        await show(cb, campaign_card(c, lang, meta), campaign_kb(cid, c["status"], lang, repeatable(c)))
        await cb.answer(t("updated", lang) if action == "prog" else None)
    elif action == "rep":  # the finished card's "repeat weekly"
        try:
            await api.put_schedule(uid, cid, "weekly", True)
        except ApiError as exc:
            await cb.answer(schedule_error(exc, lang), show_alert=True)
            return
        await cb.message.answer(t("schedule_set", lang))
        await cb.answer(t("done_action", lang))
    elif action == "more":  # the finished card's "get more": choose how many
        await cb.message.answer(t("more_prompt", lang), reply_markup=more_kb(cid, lang))
        await cb.answer()
    elif action in {f"m{n}" for n in MORE_CHOICES}:
        count = int(action[1:])
        try:
            c = await api.more(uid, cid, count)
        except ApiError as exc:
            if exc.code != "insufficient_credits":
                raise  # handlers/errors.py explains it in the user's language
            await cb.message.answer(t("more_no_credits", lang), reply_markup=balance_kb(lang, True))
            await cb.answer()
            return
        done = c["status"] != "queued"
        note = t("more_delivered" if done else "more_started", lang, n=count)
        await show(cb, f"{note}\n\n{campaign_card(c, lang, meta)}", campaign_kb(cid, c["status"], lang, repeatable(c)))
        await cb.answer(t("done_action", lang))
    elif action in ("res", "top"):
        # A new message, so a finished-search notification stays in the chat.
        await show_leads(cb, lang, api, page=1, qualified=action == "top", cid=cid, edit=False,
                         state=state)
        await cb.answer()
    elif action in ("csv", "xlsx"):
        content = await api.campaign_file(uid, cid, action)
        await cb.message.answer_document(BufferedInputFile(content, filename=f"rasd-{cid[:8]}.{action}"),
                                         caption=t("export_caption", lang))
        await cb.answer()
    else:
        await cb.answer(t("expired_button", lang), show_alert=True)


def schedule_error(exc: ApiError, lang: str) -> str:
    key = f"sched_err_{exc.code}"
    text = t(key, lang)
    return text if text != key else t("sched_err_other", lang)


async def show_schedules(cb: CallbackQuery, lang: str, api: BackendClient) -> None:
    items = await api.schedules(cb.from_user.id)
    if not items:
        await show(cb, t("no_schedules", lang), schedules_kb([], lang))
        return
    await show(cb, schedules_list(items, lang), schedules_kb(items, lang))


@router.callback_query(F.data == "s:list")
async def schedules_cb(cb: CallbackQuery, lang: str, api: BackendClient) -> None:
    await show_schedules(cb, lang, api)
    await cb.answer()


@router.callback_query(F.data.startswith("s:"))
async def schedule_action(cb: CallbackQuery, lang: str, api: BackendClient) -> None:
    """s:stop:<w|m>:<campaign id> (pause, kept until resumed) and s:res:<schedule id> (checks credits first)."""
    parts = cb.data.split(":")
    uid = cb.from_user.id
    try:
        if parts[1] == "stop" and len(parts) == 4:
            await api.put_schedule(uid, parts[3], "monthly" if parts[2] == "m" else "weekly", False)
            done = t("schedule_stopped", lang)
        elif parts[1] == "res" and len(parts) == 3:
            await api.resume_schedule(uid, parts[2])
            done = t("schedule_resumed", lang)
        else:
            await cb.answer(t("expired_button", lang), show_alert=True)
            return
    except ApiError as exc:
        await cb.answer(schedule_error(exc, lang), show_alert=True)
        return
    await show_schedules(cb, lang, api)
    await cb.answer(done)
