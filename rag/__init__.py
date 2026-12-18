"""Small, transparent local retrieval baseline. No external model calls."""

from .retrieval import knowledge_summary, retrieve, knowledge_document, save_document

__all__ = ["retrieve", "knowledge_summary", "knowledge_document", "save_document"]
