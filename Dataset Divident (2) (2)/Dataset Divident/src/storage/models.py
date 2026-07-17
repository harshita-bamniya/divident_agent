"""
SQLAlchemy ORM models for the dividend data warehouse.
"""

from sqlalchemy import (
    Column, String, Float, Integer, Date, DateTime, Text,
    UniqueConstraint, Index, ForeignKey, create_engine
)
from sqlalchemy.orm import declarative_base, relationship
from datetime import datetime

Base = declarative_base()


class Company(Base):
    __tablename__ = "companies"

    company_id   = Column(String(36),  primary_key=True)
    symbol       = Column(String(20),  nullable=False, unique=True, index=True)
    company_name = Column(String(255), nullable=False)
    isin         = Column(String(12),  nullable=True,  unique=True)
    sector       = Column(String(100), nullable=True)
    industry     = Column(String(100), nullable=True)
    source       = Column(String(50),  nullable=True)      # which API provided this record
    created_at   = Column(DateTime,    default=datetime.utcnow)
    updated_at   = Column(DateTime,    default=datetime.utcnow, onupdate=datetime.utcnow)

    dividend_events   = relationship("DividendEvent",  back_populates="company", lazy="dynamic")
    daily_prices      = relationship("DailyPrice",     back_populates="company", lazy="dynamic")
    corporate_actions = relationship("CorporateAction",back_populates="company", lazy="dynamic")

    def __repr__(self):
        return f"<Company {self.symbol}>"


class DividendEvent(Base):
    __tablename__ = "dividend_events"

    event_id         = Column(String(36),  primary_key=True)
    company_id       = Column(String(36),  ForeignKey("companies.company_id"), nullable=False, index=True)
    symbol           = Column(String(20),  nullable=False, index=True)
    company_name     = Column(String(255), nullable=True)
    ex_dividend_date = Column(Date,        nullable=False, index=True)
    record_date      = Column(Date,        nullable=True)
    dividend_amount  = Column(Float,       nullable=False)
    dividend_yield   = Column(Float,       nullable=True)
    dividend_type    = Column(String(20),  nullable=True)   # Interim / Final / Special / Others
    announcement_date= Column(Date,        nullable=True)
    source           = Column(String(50),  nullable=True)
    created_at       = Column(DateTime,    default=datetime.utcnow)

    company = relationship("Company", back_populates="dividend_events")

    __table_args__ = (
        UniqueConstraint("symbol", "ex_dividend_date", "dividend_amount", name="uq_dividend_event"),
        Index("ix_div_event_exdate", "ex_dividend_date"),
    )

    def __repr__(self):
        return f"<DividendEvent {self.symbol} {self.ex_dividend_date} ₹{self.dividend_amount}>"


class DailyPrice(Base):
    __tablename__ = "daily_prices"

    id             = Column(Integer,    primary_key=True, autoincrement=True)
    company_id     = Column(String(36), ForeignKey("companies.company_id"), nullable=False, index=True)
    symbol         = Column(String(20), nullable=False, index=True)
    trading_date   = Column(Date,       nullable=False, index=True)
    open           = Column(Float,      nullable=True)
    high           = Column(Float,      nullable=True)
    low            = Column(Float,      nullable=True)
    close          = Column(Float,      nullable=True)
    adjusted_close = Column(Float,      nullable=True)
    volume         = Column(Float,      nullable=True)
    delivery_volume= Column(Float,      nullable=True)
    source         = Column(String(50), nullable=True)

    company = relationship("Company", back_populates="daily_prices")

    __table_args__ = (
        UniqueConstraint("symbol", "trading_date", name="uq_daily_price"),
        Index("ix_daily_price_symbol_date", "symbol", "trading_date"),
    )

    def __repr__(self):
        return f"<DailyPrice {self.symbol} {self.trading_date}>"


class CorporateAction(Base):
    __tablename__ = "corporate_actions"

    action_id         = Column(String(36),  primary_key=True)
    company_id        = Column(String(36),  ForeignKey("companies.company_id"), nullable=False, index=True)
    symbol            = Column(String(20),  nullable=False, index=True)
    action_type       = Column(String(50),  nullable=False)   # SPLIT / BONUS / RIGHTS / MERGER / OTHER
    action_date       = Column(Date,        nullable=True)
    ex_date           = Column(Date,        nullable=True)
    record_date       = Column(Date,        nullable=True)
    adjustment_factor = Column(Float,       nullable=True)
    description       = Column(Text,        nullable=True)
    source            = Column(String(50),  nullable=True)
    created_at        = Column(DateTime,    default=datetime.utcnow)

    company = relationship("Company", back_populates="corporate_actions")

    __table_args__ = (
        UniqueConstraint("symbol", "action_type", "action_date", name="uq_corp_action"),
    )

    def __repr__(self):
        return f"<CorporateAction {self.symbol} {self.action_type} {self.action_date}>"


class ETLRun(Base):
    """Audit log – one row per pipeline execution."""
    __tablename__ = "etl_runs"

    run_id         = Column(String(36),  primary_key=True)
    started_at     = Column(DateTime,    default=datetime.utcnow)
    finished_at    = Column(DateTime,    nullable=True)
    status         = Column(String(20),  default="RUNNING")   # RUNNING / SUCCESS / FAILED
    companies_loaded     = Column(Integer, default=0)
    dividends_loaded     = Column(Integer, default=0)
    prices_loaded        = Column(Integer, default=0)
    corp_actions_loaded  = Column(Integer, default=0)
    errors               = Column(Text,    nullable=True)

    def __repr__(self):
        return f"<ETLRun {self.run_id} {self.status}>"


def init_db(engine):
    """Create all tables if they don't exist."""
    Base.metadata.create_all(engine)
