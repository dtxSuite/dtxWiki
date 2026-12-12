"""Expiry limits for administrator-issued password reset links."""

DEFAULT_PASSWORD_RESET_TTL_SECONDS = 30 * 60
MIN_PASSWORD_RESET_TTL_SECONDS = 5 * 60
MAX_PASSWORD_RESET_TTL_SECONDS = 24 * 60 * 60
