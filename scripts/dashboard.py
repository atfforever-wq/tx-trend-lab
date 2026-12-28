"""舊投資儀表板已併入首頁（2026-12-28）。overnight.yml 仍會呼叫本檔，只負責把舊網址轉到首頁。"""
from webpage import write_redirect

if __name__ == "__main__":
    write_redirect("dashboard.html")
