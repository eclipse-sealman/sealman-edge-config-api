from sqlalchemy import Boolean, Column, DateTime, Text
from sqlalchemy.orm import relationship

from db.base import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Text, primary_key=True)
    preferred_username = Column(Text, nullable=False)
    is_admin = Column(Boolean, nullable=False, default=False)
    # Granted by an admin in the app; is_admin is otherwise re-derived from the token on every request.
    admin_granted = Column(Boolean, nullable=False, default=False, server_default="false")
    is_new = Column(Boolean, nullable=False, default=True)
    last_active = Column(DateTime(timezone=True), nullable=True)

    teams = relationship("Team", secondary="team_assigned_users", back_populates="users")