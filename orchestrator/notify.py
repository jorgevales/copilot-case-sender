"""A Windows notification (toast) for the assistant's events (user, 2026-12-11: you work in other apps meanwhile).

A toast never takes focus by itself: no window opens, no Edge tab (on any port) or other app is brought forward.  It is
shown by Windows PowerShell (no install, no admin), hidden and in the background; when notifications are off or blocked
nothing happens.  Texts carry counts only - never an account, a name or an ID (toasts can show on screen).

Its look follows the app (user, 2026-12-12): the CCLA x FNZ intro art on black (toast/toast-hero.png), the CCLA mark
as its logo, "Processor assistant" under it and an "Open my cases" button.  A CLICK brings the app tab of the systems
Edge forward on the cases needing you (or on the one case the toast is about): PowerShell stays for up to 10 minutes
to hear the click, lets the systems Edge come to the front and writes `where` into FOCUS_FILE; qc_bar.py's
focus_worker then moves the app's one tab there.  *Proposed* until a VDI run (foreground rights after the click).
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape

APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"   # PowerShell's own toast sender
ART = Path(os.path.abspath(__file__)).parent / "toast"
FOCUS_FILE = ""                                     # set by qc_bar.py: where a click is handed over
WAIT_MINUTES = 10                                   # a click later than this (from the Action Center) does nothing
# The toast is shown and its click heard by a few lines of C# compiled in memory by Windows PowerShell (5.1 cannot
# subscribe to a toast's events itself); the source goes in through an environment variable, like the texts.
CSHARP = r"""
using System; using System.Threading; using System.Runtime.InteropServices;
using Windows.UI.Notifications; using Windows.Data.Xml.Dom;
public static class CclaToast {
  [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int p);
  public static string Show(string appId, string xml, int waitMs) {
    var doc = new XmlDocument(); doc.LoadXml(xml);
    var t = new ToastNotification(doc);
    var done = new ManualResetEvent(false); string result = "";
    t.Activated += (s, e) => { result = "activated"; AllowSetForegroundWindow(-1); done.Set(); };
    t.Dismissed += (s, e) => { if (e.Reason == ToastDismissalReason.UserCanceled) { result = "dismissed"; done.Set(); } };
    ToastNotificationManager.CreateToastNotifier(appId).Show(t);
    if (waitMs > 0) done.WaitOne(waitMs);
    return result;
  }
}"""
SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "try{$fw=[Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory();$md=Join-Path $env:windir 'System32\\WinMetadata';"
    "$cp=New-Object CodeDom.Compiler.CompilerParameters;$cp.GenerateInMemory=$true;"
    "[void]$cp.ReferencedAssemblies.AddRange([string[]]@((Join-Path $fw 'System.Runtime.WindowsRuntime.dll'),"
    "(Join-Path $fw 'System.Runtime.dll'),(Join-Path $fw 'System.Runtime.InteropServices.WindowsRuntime.dll'),"
    "(Join-Path $md 'Windows.UI.winmd'),(Join-Path $md 'Windows.Data.winmd'),(Join-Path $md 'Windows.Foundation.winmd')));"
    "Add-Type -CompilerParameters $cp -TypeDefinition $env:CCLA_CS;"
    "$f=$env:CCLA_FOCUS;$r=[CclaToast]::Show($env:CCLA_APPID,$env:CCLA_XML,$(if($f){60000*[int]$env:CCLA_WAIT}else{0}));"
    "if($f -and $r -eq 'activated'){[IO.File]::WriteAllText($f,$env:CCLA_WHERE)}}"
    # the C# could not be built here: the same toast without hearing its click (never no toast at all)
    "catch{[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]>$null;"
    "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]>$null;"
    "$x=[Windows.Data.Xml.Dom.XmlDocument]::new();$x.LoadXml($env:CCLA_XML);"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:CCLA_APPID).Show("
    "[Windows.UI.Notifications.ToastNotification]::new($x))}")


def toast_xml(title: str, text: str, clickable: bool) -> str:
    """The toast in the app's look; an image that is not there is left out (a missing image can drop the toast)."""
    art = lambda name, extra: (f'<image placement="{extra}" src="{escape((ART / name).as_uri())}"/>'
                               if (ART / name).is_file() else "")
    return ('<toast activationType="foreground" launch="open">'
            '<visual><binding template="ToastGeneric">'
            + art("toast-hero.png", "hero") + art("toast-logo.png", "appLogoOverride")
            + f"<text>{escape(str(title)[:80])}</text><text>{escape(str(text)[:200])}</text>"
            '<text placement="attribution">Processor assistant</text>'
            "</binding></visual>"
            + ('<actions><action content="Open my cases" arguments="open" activationType="foreground"/></actions>' if clickable else "")
            + "</toast>")


def notify(title: str, text: str, where: str = "assistant/needs", run=subprocess.Popen) -> bool:
    """Fire and forget (the text goes in through environment variables: never part of the command).  `where` = the
    app screen a click opens (#assistant/needs = My cases on Needs you, #assistant/<id> = that case)."""
    if os.name != "nt":
        return False
    focus = FOCUS_FILE if where else ""
    try:
        run(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", SCRIPT],
            env={**os.environ, "CCLA_XML": toast_xml(title, text, bool(focus)), "CCLA_FOCUS": focus, "CCLA_CS": CSHARP,
                 "CCLA_APPID": APP_ID, "CCLA_WHERE": where, "CCLA_WAIT": str(WAIT_MINUTES)},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except OSError:
        return False
