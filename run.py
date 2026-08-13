"""开发/生产 WSGI 入口。
用法： python run.py  或  flask --app run run
"""
from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
