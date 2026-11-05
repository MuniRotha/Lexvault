from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings are read from environment variables (or backend/.env)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "LexVault"

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://lexuser:lexpass@localhost:5432/lexvault"

    # Auth
    JWT_SECRET: str = "change-me-to-a-long-random-string"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_MINUTES: int = 15
    REFRESH_TOKEN_DAYS: int = 7
    COOKIE_SECURE: bool = False  # set True in production (HTTPS only)
    COOKIE_SAMESITE: str = "lax"
    BCRYPT_ROUNDS: int = 12  # hashing cost; tests lower this to run fast

    # CORS — JSON list in .env, e.g. ["http://localhost:3000"]
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]


settings = Settings()
