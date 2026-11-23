"""Windows 桌面弹窗提醒。"""
import subprocess
from src.工具.logging_config import get_logger

logger = get_logger(__name__)


def notify(title: str, message: str) -> bool:
    try:
        ps_script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$textNodes = $template.GetElementsByTagName("text")
$textNodes.Item(0).AppendChild($template.CreateTextNode("{title}")) > $null
$textNodes.Item(1).AppendChild($template.CreateTextNode("{message}")) > $null
$toast = [Windows.UI.Notifications.ToastNotification]::new($template)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("AShareNews").Show($toast)
"""
        subprocess.run(["powershell", "-Command", ps_script], capture_output=True, timeout=10)
        return True
    except Exception:
        return False
