import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./cremob.db")
SECRET_KEY = os.getenv("SECRET_KEY", "dev-change-me-before-deploy")
BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
DEFAULT_CURRENCY = os.getenv("DEFAULT_CURRENCY", "INR").upper()
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
