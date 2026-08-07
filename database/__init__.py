"""
Database Module for Sentrix
Database management and operations - DynamoDB implementation
"""

# Import both for backward compatibility during transition
try:
    from .dynamodb_manager import DynamoDBManager
    __all__ = ['DynamoDBManager']
except ImportError:
    # Fallback to old implementation during development
    from .database import DatabaseManager
    DynamoDBManager = DatabaseManager  # Alias for compatibility
    __all__ = ['DatabaseManager', 'DynamoDBManager']