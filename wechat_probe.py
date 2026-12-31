#!/usr/bin/python3
"""Test one open Linux WeChat conversation over AT-SPI. Read-only unless --send-once."""

import argparse
import re
import secrets
import time

try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi as A, GLib
except (ImportError, ValueError) as exc:
    raise SystemExit("缺少 PyGObject 或 AT-SPI。Ubuntu/Debian：sudo apt install python3-gi gir1.2-atspi-2.0") from exc


def children(node):
    for i in range(node.get_child_count()):
        child = node.get_child_at_index(i)
        if child is None:
            raise RuntimeError("介面正在變動，請保持測試群開啟後重新執行。")
        yield child


def one(nodes, label):
    items = list(nodes)
    if len(items) != 1:
        raise RuntimeError(f"{label}：找到 {len(items)} 個，無法唯一確認。")
    return items[0]


def visible(node):
    return node.get_state_set().contains(A.StateType.SHOWING)


def controls(app, group):
    context = GLib.MainContext.default()
    for _ in range(100):
        if not context.pending():
            break
        context.iteration(False)
    app.clear_cache()
    pending = list(children(app))
    lists, editors, buttons, titles = [], [], [], []
    for _ in range(2000):
        if not pending:
            break
        node = pending.pop()
        if not visible(node):
            continue
        role = node.get_role()
        if role == A.Role.DIALOG:
            raise RuntimeError("請先關閉微信對話框。")
        if role == A.Role.LIST:
            if node.get_name() in {"Messages", "消息", "訊息"}:
                lists.append(node)
            # Never search message bodies or the chat list for a matching title.
            continue
        if role in {A.Role.TEXT, A.Role.ENTRY} and node.get_name() == group:
            editors.append(node)
        if role == A.Role.LABEL and node.get_name() == group:
            titles.append(node)
        if role == A.Role.PUSH_BUTTON and node.get_name() in {"Send", "发送", "發送", "傳送"}:
            buttons.append(node)
        pending.extend(children(node))
    if pending:
        raise RuntimeError("微信介面過大，無法確認目標。")
    messages = one(lists, "訊息列表")
    one(titles, "與測試群同名的標題")
    editor = one(editors, "與測試群同名的輸入框")
    return messages, editor, buttons


def latest(messages):
    n = messages.get_child_count()
    if not n:
        return ""
    row = messages.get_child_at_index(n - 1)
    if row is None or not visible(row):
        raise RuntimeError("看不到最新訊息，請捲至測試群底部。")
    return (row.get_name() or "").strip()


def send_action(buttons):
    button = one(buttons, "發送按鈕")
    if not button.get_action_iface():
        raise RuntimeError("按鈕未提供 AT-SPI 動作。")
    index = one((i for i in range(button.get_n_actions())
                 if button.get_action_name(i).lower() in {"click", "press"}), "發送動作")
    return button, index


def reply_once(app, group, trigger, reply):
    messages, editor, buttons = controls(app, group)
    send_action(buttons)
    if not editor.get_editable_text_iface() or not editor.get_text_iface():
        raise RuntimeError("微信未提供可讀寫的輸入框。")
    if latest(messages) != trigger or A.Text.get_text(editor, 0, -1) != "":
        raise RuntimeError("最新訊息已變動或已有草稿，停止。")
    if not editor.set_text_contents(reply):
        raise RuntimeError("微信未接受文字寫入，請檢查草稿。")
    time.sleep(0.3)
    messages, current, buttons = controls(app, group)
    button, index = send_action(buttons)
    if (current != editor or latest(messages) != trigger
            or not button.get_state_set().contains(A.StateType.ENABLED)
            or A.Text.get_text(current, 0, -1) != reply):
        raise RuntimeError("未能再次確認會話、按鈕或草稿，未點發送。請檢查草稿。")
    print("嘗試發送一次；請在另一台手機確認送達，不會自動重試。", flush=True)
    if not button.do_action(index):
        raise RuntimeError("發送動作未獲確認，請檢查測試群和草稿。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", help="目前已打開、名稱唯一的測試群")
    parser.add_argument("nickname", help="機器人的群暱稱，不含 @")
    parser.add_argument("--send-once", action="store_true", help="命中測試碼後實際回覆一次")
    args = parser.parse_args()
    if not args.group.strip() or not args.nickname.strip():
        parser.error("群名及暱稱不能留空")
    A.init()
    desktop = A.get_desktop(0)
    if desktop is None:
        raise RuntimeError("無法連線至桌面無障礙服務，請從本機圖形桌面執行。")
    app = one((a for a in children(desktop) if a.get_name().lower() in
               {"wechat", "weixin", "微信"}), "微信無障礙應用程式（請確認已開啟無障礙功能）")
    app.set_cache_mask(A.Cache.NONE)
    messages, editor, buttons = controls(app, args.group)
    latest(messages)
    print(f"已辨識會話。可編輯介面：{bool(editor.get_editable_text_iface())}；發送按鈕：{len(buttons)}")
    if args.send_once:
        send_action(buttons)
    code = "ping-" + secrets.token_hex(4)
    pattern = re.compile(r"@" + re.escape(args.nickname) + r"\s+" + code)
    print("實際回覆一次" if args.send_once else "只讀測試，不會發送")
    print(f"請另一位成員在 90 秒內 @ 選取機器人並輸入 {code}。請勿切換會話。", flush=True)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        time.sleep(1)
        messages, _, _ = controls(app, args.group)
        text = latest(messages)
        if pattern.fullmatch(text):
            print("已讀到指定的 @ 文字及測試碼。")
            if args.send_once:
                reply_once(app, args.group, text, "pong-" + code[5:])
            return
    raise RuntimeError("逾時：未在最新一列讀到符合的文字。請確認群暱稱、訊息格式及無障礙支援。")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    except GLib.Error as exc:
        raise SystemExit(f"無障礙介面錯誤（{exc.code}），請檢查會話與草稿。") from exc
