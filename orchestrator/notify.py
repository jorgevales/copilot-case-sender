"""A Windows notification (toast) for the assistant's events (user, 2026-12-11: you work in other apps meanwhile).

A toast never takes focus: no window opens, no Edge tab (on any port) or other app is brought forward or interrupted.
It is shown by Windows PowerShell (no install, no admin), hidden and in the background; when notifications are off or
blocked nothing happens.  Texts carry counts only - never an account, a name or an ID (toasts can show on screen).
"""
from __future__ import annotations

import os
import subprocess

APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"   # PowerShell's own toast sender
SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]>$null;"
    "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
    "$x=$t.GetElementsByTagName('text');$x.Item(0).AppendChild($t.CreateTextNode($env:CCLA_TITLE))>$null;"
    "$x.Item(1).AppendChild($t.CreateTextNode($env:CCLA_TEXT))>$null;"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('" + APP_ID + "').Show("
    "[Windows.UI.Notifications.ToastNotification]::new($t))")


def notify(title: str, text: str, run=subprocess.Popen) -> bool:
    """Fire and forget (the text goes in through environment variables: never part of the command)."""
    if os.name != "nt":
        return False
    try:
        run(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", SCRIPT],
            env={**os.environ, "CCLA_TITLE": str(title)[:80], "CCLA_TEXT": str(text)[:200]},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except OSError:
        return False
