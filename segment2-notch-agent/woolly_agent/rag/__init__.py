"""Grounded local CLI inspection and opt-in web search cached into SQLite RAG."""

from .lookup import inspect_installed_cli_help, search_web_duckduckgo

__all__ = ["inspect_installed_cli_help", "search_web_duckduckgo"]
