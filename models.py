from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import Numeric, UniqueConstraint
from sqlalchemy.orm import validates

from extensions import db

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(20), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    id_number = db.Column(db.String(50), nullable=True)
    is_online = db.Column(db.Boolean, default=False)
    last_seen = db.Column(db.DateTime)
    balance = db.Column(db.Float, default=0.0)  # USD now
    is_admin = db.Column(db.Boolean, default=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    email = db.Column(db.String(120), unique=True, nullable=True)
    country = db.Column(db.String(100), nullable=True)
    otp_code = db.Column(db.String(6), nullable=True)
    otp_expiry = db.Column(db.DateTime, nullable=True)
    is_verified = db.Column(db.Boolean, default=False)
    user_dp_pic = db.Column(db.String(255), nullable=True)
    bio = db.Column(db.String(255), default="")
class UserDeviceToken(db.Model):
    __tablename__ = "user_device_tokens"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer,nullable=False,index=True)
    token = db.Column(db.String(500),nullable=False,unique=True)
    created_at = db.Column(db.DateTime,default=datetime.utcnow,nullable=False)
    updated_at = db.Column(db.DateTime,default=datetime.utcnow,onupdate=datetime.utcnow,nullable=False)
class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer)
    title = db.Column(db.String(255))
    message = db.Column(db.Text)
    is_read = db.Column(
        db.Boolean,
        default=False
    )
    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )
class Gift(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50))
    value = db.Column(db.Float)  # internal value for payout calculations
    price = db.Column(db.Float)
    payout = db.Column(db.Float)
    icon = db.Column(db.String(255))
class Like(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False)
    post_id = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_active = db.Column(db.Boolean, default=True)
    rewarded = db.Column(db.Boolean, default=False)
class Post(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False)
    anon_name = db.Column(db.String(100))
    content = db.Column(db.Text)
    media_url = db.Column(db.String(255))
    media_type = db.Column(db.String(20))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
class Buddy(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer)
    buddy_id = db.Column(db.Integer)
    buddy_name = db.Column(db.String(150))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    seen = db.Column(db.Boolean, default=False)   # NEW
    user_dp_pic = db.Column(
        db.String(255),
        default='default_avatar.png'
    )
    bio = db.Column(
        db.String(255),
        default=""
    )
class Wallet(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, unique=True)
    balance = db.Column(db.Float, default=0.0)
class Earning(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer)
    amount = db.Column(db.Float)
    status = db.Column(db.String(20), default="pending")
    seen = db.Column(db.Boolean, default=False)   # NEW
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
class GiftTransaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer)
    receiver_id = db.Column(db.Integer)
    post_id = db.Column(db.Integer)
    gift_id = db.Column(db.Integer)
    quantity = db.Column(db.Integer, default=1)
    total_amount = db.Column(db.Float)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
class UserGiftBalance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False)
    gift_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, default=0)
class ChatMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    media_url = db.Column(db.String(500))
    file_name = db.Column(db.String(255), nullable=True)
    mime_type = db.Column(db.String(150), nullable=True)
    sender_id = db.Column(db.Integer, index=True)
    media_type = db.Column(db.String(50))
    receiver_id = db.Column(db.Integer, index=True)
    message = db.Column(db.Text)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    deleted_for_sender = db.Column(db.Boolean,nullable=False,default=False)
    deleted_for_receiver = db.Column(db.Boolean,nullable=False,default=False)
    edited = db.Column(db.Boolean,nullable=False,default=False)
    message_type = db.Column(db.String(20),nullable=False,default="text",)
    call_id = db.Column(db.String(36),nullable=True,index=True,)
    call_duration = db.Column(db.Integer,nullable=True,)
    __table_args__ = (db.UniqueConstraint("call_id","sender_id",name="uq_chat_message_call_sender",),)
class CallSession(db.Model):
    __tablename__ = "call_sessions"

    id = db.Column(db.Integer, primary_key=True)

    # Unique identifier shared by all events for this call.
    call_id = db.Column(db.String(36), nullable=False, unique=True, index=True)

    caller_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True,
    )

    receiver_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True,
    )

    call_type = db.Column(
        db.String(10),
        nullable=False,
        default="voice",
    )

    status = db.Column(
        db.String(20),
        nullable=False,
        default="calling",
        index=True,
    )

    end_reason = db.Column(db.String(30), nullable=True)

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
    )

    ringing_at = db.Column(db.DateTime, nullable=True)

    accepted_at = db.Column(db.DateTime, nullable=True)

    # Set when the actual media connection is established.
    connected_at = db.Column(db.DateTime, nullable=True)

    ended_at = db.Column(db.DateTime, nullable=True)

    duration_seconds = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )

    # Protects call-history generation against repeated MQTT events.
    history_created = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
    )

    def __repr__(self):
        return (
            f"<CallSession call_id={self.call_id!r} "
            f"status={self.status!r}>"
        )
class ChatClear(db.Model):
    __tablename__ = "chat_clears"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        nullable=False,
        index=True
    )

    other_user_id = db.Column(
        db.Integer,
        nullable=False,
        index=True
    )

    cleared_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )
class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False)
    post_id = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
class DepositTransaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False)
    paypal_order_id = db.Column(
        db.String(100),
        unique=True,
        nullable=False
    )
    amount = db.Column(db.Float, nullable=False)   # USD
    status = db.Column(
        db.String(20),
        default="pending"
    )
    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )
class WithdrawalRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    account_name = db.Column(db.String(150))
    bank_name = db.Column(db.String(150))
    account_number = db.Column(db.String(100))
    method = db.Column(db.String(20),nullable=False,default="bank")
    paypal_email = db.Column(db.String(255),nullable=True)
    phone_number = db.Column(db.String(50),nullable=True)
    status = db.Column(
        db.String(20),
        default="pending"
    )  # pending, approved, rejected
    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )
    processed_at = db.Column(
        db.DateTime,
        nullable=True
    )
# ============================================================
# MODEL VALIDATORS
# ============================================================

@validates("email")
def validate_email(self, key, value):
    if value:
        value = value.strip().lower()
    return value


@validates("phone")
def validate_phone(self, key, value):
    if value:
        value = value.strip()
    return value


# ============================================================
# APPLICATION CONSTANTS
# ============================================================

LIKE_EARN = Decimal("0.0010")
COMMENT_EARN = Decimal("0.0025")


# ============================================================
# EXPORTS
# ============================================================

__all__ = [
    "User",
    "Notification",
    "Gift",
    "Post",
    "Like",
    "Comment",
    "Buddy",
    "Wallet",
    "Earning",
    "GiftTransaction",
    "UserGiftBalance",
    "ChatMessage",
    "ChatClear",
    "EditMessage",
    "DepositTransaction",
    "WithdrawalRequest",
    "LIKE_EARN",
    "UserDeviceToken",
    "COMMENT_EARN",
]