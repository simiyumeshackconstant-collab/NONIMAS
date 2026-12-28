from datetime import datetime, timezone, timedelta
from decimal import Decimal
import uuid
import mimetypes
import os
import firebase_admin
from firebase_admin import credentials, messaging
from flask import Blueprint, request, jsonify, current_app,url_for, redirect
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    jwt_required,
    get_jwt_identity
)

import cloudinary
import cloudinary.uploader

from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash
from mqtt_service import mqtt_service
from extensions import (
    db,
    jwt
)

from models import (
    User,
    Buddy,
    UserDeviceToken,
    Post,
    Like,
    Comment,
    Earning,
    LIKE_EARN,
    COMMENT_EARN,
    Wallet,
    DepositTransaction,
    WithdrawalRequest,
    ChatMessage,
    ChatClear,
    Gift,
    GiftTransaction,
    Notification,

    UserGiftBalance
)

from helpers import (
    generate_otp,
    send_otp_email,
    success_response,
    error_response,
    verify_password,
    allowed_file,
    add_to_wallet,
    send_incoming_call_notification,
    create_buddy_milestone,
    format_utc_timestamp,
    send_chat_message_notification
)


# ==========================================================
# ANDROID API BLUEPRINT
# ==========================================================

api_bp = Blueprint("api", __name__)


@api_bp.post("/auth/register")
def register():

    data = request.get_json(silent=True)

    if not data:
        return error_response("Invalid request")

    full_name = data.get("full_name", "").strip()
    phone = data.get("phone", "").strip()
    email = data.get("email")
    country = data.get("country")
    password = data.get("password")
    confirm_password = data.get("confirm_password")

    if not full_name:
        return error_response("Full name is required")

    if not phone:
        return error_response("Phone number is required")

    if not password:
        return error_response("Password is required")

    if password != confirm_password:
        return error_response("Passwords do not match")

    existing_phone = User.query.filter_by(
        phone=phone
    ).first()

    if existing_phone:
        return error_response(
            "Phone already exists"
        )

    if email:

        email = email.strip().lower()

        existing_email = User.query.filter_by(
            email=email
        ).first()

        if existing_email:
            return error_response(
                "Email already exists"
            )

    otp = generate_otp()

    user = User(
        full_name=full_name,
        phone=phone,
        password=generate_password_hash(password),
        email=email,
        country=country,
        otp_code=otp,
        otp_expiry=datetime.utcnow() + timedelta(minutes=5),
        is_verified=False
    )

    db.session.add(user)
    db.session.commit()

    if email:

        try:
            send_otp_email(
                email,
                otp
            )

        except Exception as e:
            print(e)

    return success_response(
        "Registration successful. Verify your account using the OTP sent to your email.",
        {
            "user_id": user.id,
            "email": user.email,
            "phone": user.phone,
            "requires_verification": True
        },
        201
    )

@api_bp.post("/auth/login")
def login():

    data = request.get_json(silent=True)

    if not data:
        return error_response(
            "Invalid request"
        )

    identifier = data.get(
        "identifier",
        ""
    ).strip().lower()

    password = data.get(
        "password",
        ""
    )

    if not identifier:
        return error_response(
            "Phone or email is required"
        )

    if not password:
        return error_response(
            "Password is required"
        )

    if "@" in identifier:

        user = User.query.filter_by(
            email=identifier
        ).first()

    else:

        user = User.query.filter_by(
            phone=identifier
        ).first()

    if not user:
        return error_response(
            "Invalid login details",
            401
        )

    if not verify_password(
        user.password,
        password
    ):
        return error_response(
            "Invalid login details",
            401
        )

    # ----------------------------------------------------------
    # USER EXISTS BUT HAS NOT VERIFIED ACCOUNT
    # ----------------------------------------------------------

    if not user.is_verified:

        return success_response(
            "Account not verified",
            {
                "user_id": user.id,
                "email": user.email,
                "phone": user.phone,
                "requires_verification": True
            }
        )

    # ----------------------------------------------------------
    # VERIFIED USER
    # ----------------------------------------------------------

    access_token = create_access_token(
        identity=str(user.id)
    )

    refresh_token = create_refresh_token(
        identity=str(user.id)
    )

    return success_response(
        "Login successful",
        {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "requires_verification": False,
            "user": {
                "id": user.id,
                "full_name": user.full_name,
                "phone": user.phone,
                "email": user.email,
                "country": user.country,
                "bio": user.bio,
                "user_dp_pic": user.user_dp_pic,
                "is_verified": user.is_verified,
                "is_admin": user.is_admin
            }
        }
    )
    
@api_bp.post("/auth/verify-account")
def verify_account():

    data = request.get_json(silent=True)

    if not data:
        return error_response("Invalid request")

    user_id = data.get("user_id")
    otp = data.get("otp", "").strip()

    if not user_id:
        return error_response("User ID is required")

    if not otp:
        return error_response("OTP is required")

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    if otp != user.otp_code:
        return error_response(
            "Invalid OTP"
        )

    if datetime.utcnow() > user.otp_expiry:
        return error_response(
            "OTP expired"
        )

    user.is_verified = True
    user.otp_code = None
    user.otp_expiry = None

    db.session.commit()

    access_token = create_access_token(
        identity=str(user.id)
    )

    refresh_token = create_refresh_token(
        identity=str(user.id)
    )

    return success_response(
        "Account verified successfully",
        {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "user": {
                "id": user.id,
                "full_name": user.full_name,
                "phone": user.phone,
                "email": user.email,
                "country": user.country,
                "bio": user.bio,
                "user_dp_pic": user.user_dp_pic,
                "is_verified": user.is_verified,
                "is_admin": user.is_admin
            }
        }
    )


@api_bp.post("/auth/resend-otp")
def resend_otp():

    data = request.get_json(silent=True)

    if not data:
        return error_response(
            "Invalid request"
        )

    user_id = data.get("user_id")

    if not user_id:
        return error_response(
            "User ID is required"
        )

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    otp = generate_otp()

    user.otp_code = otp
    user.otp_expiry = datetime.utcnow() + timedelta(
        minutes=5
    )

    db.session.commit()

    try:
        if user.email:
            send_otp_email(
                user.email,
                otp
            )

    except Exception as e:
        print(e)

    return success_response(
        "OTP sent successfully"
    )


@api_bp.get("/auth/me")
@jwt_required()
def me():

    user_id = get_jwt_identity()

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    return success_response(
        "Profile loaded",
        {
            "id": user.id,
            "full_name": user.full_name,
            "phone": user.phone,
            "email": user.email,
            "country": user.country,
            "bio": user.bio,
            "user_dp_pic": user.user_dp_pic,
            "is_verified": user.is_verified,
            "is_admin": user.is_admin
        }
    )
@api_bp.post("/auth/logout")
@jwt_required()
def logout():

    user_id = get_jwt_identity()

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    user.is_online = False
    user.last_seen = datetime.utcnow()

    db.session.commit()

    return success_response(
        "Logged out successfully"
    )
# ==========================================================
# JWT ERROR HANDLERS
# ==========================================================

@jwt.expired_token_loader
def expired_token_callback(jwt_header, jwt_payload):
    return error_response(
        "Access token has expired",
        401
    )


@jwt.invalid_token_loader
def invalid_token_callback(error):
    return error_response(
        "Invalid access token",
        401
    )


@jwt.unauthorized_loader
def missing_token_callback(error):
    return error_response(
        "Authorization token is required",
        401
    )


@jwt.needs_fresh_token_loader
def fresh_token_required(jwt_header, jwt_payload):
    return error_response(
        "Fresh token required",
        401
    )


@jwt.revoked_token_loader
def revoked_token_callback(jwt_header, jwt_payload):
    return error_response(
        "Token has been revoked",
        401
    )
@api_bp.post("/auth/refresh")
@jwt_required(refresh=True)
def refresh():
    user_id = get_jwt_identity()

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    if not user.is_verified:
        return error_response(
            "Account is not verified",
            401
        )

    access_token = create_access_token(
        identity=str(user.id)
    )

    return success_response(
        "Access token refreshed",
        {
            "access_token": access_token
        }
    )


# ==========================================================
# API ERROR HANDLERS
# ==========================================================

@api_bp.errorhandler(400)
def bad_request(error):
    return error_response(
        "Bad request",
        400
    )


@api_bp.errorhandler(401)
def unauthorized(error):
    return error_response(
        "Unauthorized",
        401
    )


@api_bp.errorhandler(403)
def forbidden(error):
    return error_response(
        "Forbidden",
        403
    )


@api_bp.errorhandler(404)
def not_found(error):
    return error_response(
        "Resource not found",
        404
    )


@api_bp.errorhandler(405)
def method_not_allowed(error):
    return error_response(
        "Method not allowed",
        405
    )


@api_bp.errorhandler(500)
def internal_server_error(error):
    db.session.rollback()

    return error_response(
        "Internal server error",
        500
    )

# ==========================================================
# FEED
# ==========================================================

@api_bp.get("/posts")
@jwt_required()
def get_posts_api():

    user_id = int(get_jwt_identity())

    posts = Post.query.order_by(
        Post.created_at.desc()
    ).all()

    post_ids = [p.id for p in posts]

    likes_data = db.session.query(
        Like.post_id,
        db.func.count(Like.id)
    ).filter(
        Like.post_id.in_(post_ids),
        Like.is_active == True
    ).group_by(
        Like.post_id
    ).all()

    likes_map = {
        post_id: count
        for post_id, count in likes_data
    }

    comments_data = db.session.query(
        Comment.post_id,
        db.func.count(Comment.id)
    ).filter(
        Comment.post_id.in_(post_ids)
    ).group_by(
        Comment.post_id
    ).all()

    comments_map = {
        post_id: count
        for post_id, count in comments_data
    }

    user_likes = Like.query.filter(
        Like.user_id == user_id,
        Like.post_id.in_(post_ids),
        Like.is_active == True
    ).all()

    liked_posts = {
        like.post_id
        for like in user_likes
    }

    data = []

    for post in posts:

        owner = User.query.get(post.user_id)

        data.append({

            "id": post.id,

            "content": post.content,

            "media": post.media_url,

            "type": post.media_type,

            "user": {
                "id": post.user_id,
                "name": owner.full_name if owner else "Unknown",
                "dp": (
                    owner.user_dp_pic
                    if owner and owner.user_dp_pic
                    else "default_avatar.png"
                )
            },

            "likes": likes_map.get(
                post.id,
                0
            ),

            "comments": comments_map.get(
                post.id,
                0
            ),

            "liked": post.id in liked_posts,

            "created_at": (
                post.created_at.strftime(
                    "%Y-%m-%d %H:%M"
                )
                if post.created_at
                else None
            )
        })

    return success_response(
        "Posts loaded",
        data
    )

# ==========================================================
# CREATE POST
# ==========================================================

@api_bp.post("/posts")
@jwt_required()
def create_post_api():

    try:

        user_id = int(
            get_jwt_identity()
        )

        content = request.form.get(
            "content",
            ""
        ).strip()

        file = request.files.get("file")

        media_url = None
        media_type = None

        # ======================================================
        # MEDIA
        # ======================================================

        if file and file.filename:

            original_filename = file.filename.strip()

            # --------------------------------------------------
            # Get extension from filename
            # --------------------------------------------------

            extension = os.path.splitext(
                original_filename
            )[1].lower()

            # --------------------------------------------------
            # Get MIME type
            # --------------------------------------------------

            mime_type = (
                file.mimetype or ""
            ).lower()

            # --------------------------------------------------
            # If Android didn't provide an extension,
            # determine it from MIME type.
            # --------------------------------------------------

            if not extension:

                mime_extensions = {

                    "image/jpeg": ".jpg",
                    "image/jpg": ".jpg",
                    "image/png": ".png",
                    "image/gif": ".gif",
                    "image/webp": ".webp",

                    "video/mp4": ".mp4",
                    "video/webm": ".webm",
                    "video/quicktime": ".mov",

                    "application/pdf": ".pdf",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx"
                }

                extension = mime_extensions.get(
                    mime_type,
                    ""
                )

            # --------------------------------------------------
            # Still no extension = unsupported file
            # --------------------------------------------------

            if not extension:

                return error_response(
                    "Unable to determine file type"
                )

            # --------------------------------------------------
            # Normalize extension
            # --------------------------------------------------

            ext = extension.replace(
                ".",
                ""
            ).lower()

            # --------------------------------------------------
            # Supported types
            # --------------------------------------------------

            image_extensions = {
                "png",
                "jpg",
                "jpeg",
                "gif",
                "webp"
            }

            video_extensions = {
                "mp4",
                "webm",
                "mov"
            }

            document_extensions = {
                "pdf",
                "docx"
            }

            # --------------------------------------------------
            # Determine media type
            # --------------------------------------------------

            if ext in image_extensions:

                media_type = "image"

            elif ext in video_extensions:

                media_type = "video"

            elif ext in document_extensions:

                media_type = "file"

            else:

                return error_response(
                    "Unsupported file type"
                )

            # --------------------------------------------------
            # Upload to Cloudinary
            # --------------------------------------------------

            upload = cloudinary.uploader.upload(
                file,
                resource_type="auto"
            )

            media_url = upload.get(
                "secure_url"
            )

            if not media_url:

                raise Exception(
                    "Media upload failed"
                )

        # ======================================================
        # CREATE POST
        # ======================================================

        post = Post(

            user_id=user_id,

            anon_name="Anonymous",

            content=content,

            media_url=media_url,

            media_type=media_type

        )

        db.session.add(post)

        db.session.commit()

        return success_response(
            "Post created successfully",
            {
                "post_id": post.id
            },
            201
        )

    except Exception as e:

        db.session.rollback()

        return error_response(
            str(e),
            500
        )
# ==========================================================
# LIKE / UNLIKE
# ==========================================================
@api_bp.post("/posts/<int:post_id>/like")
@jwt_required()
def like_post_api(post_id):

    user_id = int(
        get_jwt_identity()
    )

    post = Post.query.get(post_id)

    if not post:
        return error_response(
            "Post not found",
            404
        )

    like = Like.query.filter_by(
        user_id=user_id,
        post_id=post_id
    ).first()

    if not like:

        # First like
        like = Like(
            user_id=user_id,
            post_id=post_id,
            is_active=True,
            rewarded=False
        )

        db.session.add(like)

    else:

        # Toggle like / unlike
        like.is_active = not like.is_active

    # IMPORTANT:
    # Commit the like/unlike change.
    db.session.commit()

    total_likes = Like.query.filter_by(
        post_id=post_id,
        is_active=True
    ).count()

    return success_response(
        "Like updated",
        {
            "liked": like.is_active,
            "likes": total_likes
        }
    )
# ==========================================================
# ADD COMMENT
# ==========================================================

@api_bp.post("/posts/<int:post_id>/comments")
@jwt_required()
def add_comment_api(post_id):

    user_id = int(
        get_jwt_identity()
    )

    data = request.get_json(
        silent=True
    )

    if not data:
        return error_response(
            "Invalid request"
        )

    text = data.get(
        "comment",
        ""
    ).strip()

    if not text:
        return error_response(
            "Comment cannot be empty"
        )

    post = Post.query.get(post_id)

    if not post:
        return error_response(
            "Post not found",
            404
        )

    comment = Comment(
        user_id=user_id,
        post_id=post_id,
        comment=text
    )

    db.session.add(comment)
    db.session.commit()

    total_comments = Comment.query.filter_by(
        post_id=post_id
    ).count()

    return success_response(
        "Comment added successfully",
        {
            "comment_id": comment.id,
            "comments": total_comments
        },
        201
    )


# ==========================================================
# GET COMMENTS
# ==========================================================

@api_bp.get("/posts/<int:post_id>/comments")
@jwt_required()
def get_comments_api(post_id):

    comments = Comment.query.filter_by(
        post_id=post_id
    ).order_by(
        Comment.created_at.asc()
    ).all()

    results = []

    for comment in comments:

        user = User.query.get(
            comment.user_id
        )

        results.append({

            "id": comment.id,

            "user": {
                "id": comment.user_id,
                "name": (
                    user.full_name
                    if user
                    else "Unknown"
                ),
                "dp": (
                    user.user_dp_pic
                    if user and user.user_dp_pic
                    else "default_avatar.png"
                )
            },

            "comment": comment.comment,

            "created_at": (
                comment.created_at.strftime(
                    "%Y-%m-%d %H:%M"
                )
                if comment.created_at
                else None
            )

        })

    return success_response(
        "Comments loaded",
        results
    )
# ==========================================================
# MY PROFILE / UPDATE DP
# ==========================================================

@api_bp.route("/profile/me", methods=["GET", "PUT"])
@jwt_required()
def my_profile():

    user_id = int(get_jwt_identity())

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )
    
    if request.method == "PUT":

        data = request.get_json(silent=True)

        if not data:
            return error_response(
                "Invalid request"
            )

        full_name = data.get("full_name")
        bio = data.get("bio")

        if full_name:
            user.full_name = full_name.strip()

        if bio is not None:
            user.bio = bio

        db.session.commit()
        #followers and following count
    followers_count = Buddy.query.filter_by(
        buddy_id=user_id
    ).count()
    following_count = Buddy.query.filter_by(
        user_id=user_id
    ).count()
        #posts
    posts_count = Post.query.filter_by(
        user_id=user_id
    ).count()

    return success_response(
        "Profile loaded",
        {
            "id": user.id,
            "full_name": user.full_name,
            "phone": user.phone,
            "email": user.email,
            "country": user.country,
            "bio": user.bio,
            "user_dp_pic": user.user_dp_pic or "default_avatar.png",
            "is_online": user.is_online,
            "last_seen": user.last_seen,
            "is_verified": user.is_verified,
            "followers": followers_count,
            "following": following_count,
            "posts": posts_count
        }
    )
@api_bp.get("/profile/me/posts")
@jwt_required()
def my_posts_api():

    user_id = int(get_jwt_identity())

    posts = Post.query.filter_by(
        user_id=user_id
    ).order_by(
        Post.created_at.desc()
    ).all()

    post_ids = [post.id for post in posts]

    likes_data = db.session.query(
        Like.post_id,
        db.func.count(Like.id)
    ).filter(
        Like.post_id.in_(post_ids),
        Like.is_active == True
    ).group_by(
        Like.post_id
    ).all() if post_ids else []

    likes_map = dict(likes_data)

    comments_data = db.session.query(
        Comment.post_id,
        db.func.count(Comment.id)
    ).filter(
        Comment.post_id.in_(post_ids)
    ).group_by(
        Comment.post_id
    ).all() if post_ids else []

    comments_map = dict(comments_data)

    user_likes = Like.query.filter(
        Like.user_id == user_id,
        Like.post_id.in_(post_ids),
        Like.is_active == True
    ).all() if post_ids else []

    liked_posts = {
        like.post_id for like in user_likes
    }

    data = []

    for post in posts:

        owner = User.query.get(post.user_id)

        data.append({

            "id": post.id,

            "content": post.content,

            "media": post.media_url,

            "type": post.media_type,

            "user": {
                "id": post.user_id,
                "name": owner.full_name if owner else "Unknown",
                "dp": (
                    owner.user_dp_pic
                    if owner and owner.user_dp_pic
                    else "default_avatar.png"
                )
            },

            "likes": likes_map.get(post.id, 0),

            "comments": comments_map.get(post.id, 0),

            "liked": post.id in liked_posts,

            "created_at": (
                post.created_at.strftime("%Y-%m-%d %H:%M")
                if post.created_at
                else None
            )
        })

    return success_response(
        "My posts loaded",
        data
    )


# ==========================================================
# USER PROFILE
# ==========================================================

@api_bp.get("/profile/<int:user_id>")
@jwt_required()
def user_profile_api(user_id):

    current_id = int(
        get_jwt_identity()
    )

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    i_added = Buddy.query.filter_by(
        user_id=current_id,
        buddy_id=user_id
    ).first()

    added_me = Buddy.query.filter_by(
        user_id=user_id,
        buddy_id=current_id
    ).first()


    followers_count = Buddy.query.filter_by(
        buddy_id=user_id
    ).count()


    following_count = Buddy.query.filter_by(
        user_id=user_id
    ).count()
        #posts count
    posts_count = Post.query.filter_by(
        user_id=user_id
    ).count()


    return success_response(
        "Profile loaded",
        {
            "id": user.id,
            "full_name": user.full_name,
            "dp": user.user_dp_pic or "default_avatar.png",
            "bio": user.bio,
            "is_online": user.is_online,
            "last_seen": user.last_seen,
            "followers": followers_count,
            "following": following_count,
            "posts": posts_count,
            "i_added": bool(i_added),
            "added_me": bool(added_me),
            "is_mutual": bool(
                i_added and added_me
            )
        }
    )
@api_bp.get("/profile/<int:user_id>/userposts")
@jwt_required()
def userposts_api(user_id):

    current_id = int(get_jwt_identity())

    profile_user = User.query.get(user_id)

    if not profile_user:
        return error_response("User not found", 404)

    posts = Post.query.filter_by(
        user_id=user_id
    ).order_by(
        Post.created_at.desc()
    ).all()

    post_ids = [post.id for post in posts]

    # --------------------------------
    # LIKE COUNTS
    # --------------------------------

    likes_data = db.session.query(
        Like.post_id,
        db.func.count(Like.id)
    ).filter(
        Like.post_id.in_(post_ids),
        Like.is_active == True
    ).group_by(
        Like.post_id
    ).all() if post_ids else []

    likes_map = dict(likes_data)

    # --------------------------------
    # COMMENT COUNTS
    # --------------------------------

    comments_data = db.session.query(
        Comment.post_id,
        db.func.count(Comment.id)
    ).filter(
        Comment.post_id.in_(post_ids)
    ).group_by(
        Comment.post_id
    ).all() if post_ids else []

    comments_map = dict(comments_data)

    # --------------------------------
    # CURRENT USER'S LIKES
    # --------------------------------

    user_likes = Like.query.filter(
        Like.user_id == current_id,
        Like.post_id.in_(post_ids),
        Like.is_active == True
    ).all() if post_ids else []

    liked_posts = {
        like.post_id for like in user_likes
    }

    # --------------------------------
    # BUILD RESPONSE
    # --------------------------------

    data = []

    for post in posts:

        owner = User.query.get(post.user_id)

        data.append({
            "id": post.id,
            "content": post.content,
            "media": post.media_url,
            "type": post.media_type,

            "user": {
                "id": post.user_id,
                "name": owner.full_name if owner else "Unknown",
                "dp": (
                    owner.user_dp_pic
                    if owner and owner.user_dp_pic
                    else "default_avatar.png"
                )
            },

            "likes": likes_map.get(post.id, 0),
            "comments": comments_map.get(post.id, 0),
            "liked": post.id in liked_posts,

            "created_at": (
                post.created_at.strftime("%Y-%m-%d %H:%M")
                if post.created_at else None
            )
        })

    return success_response(
        "Posts loaded",
        data
    )
# ==========================================================
# USER INFO
# ==========================================================

@api_bp.get("/profile/<int:user_id>/info")
@jwt_required()
def user_info_api(user_id):

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    return success_response(
        "User information loaded",
        {
            "id": user.id,
            "name": user.full_name,
            "dp": user.user_dp_pic or "default_avatar.png",
            "is_online": user.is_online,
            "last_seen": user.last_seen
        }
    )


# ==========================================================
# FOLLOWERS
# ==========================================================

@api_bp.get("/profile/<int:user_id>/followers")
@jwt_required()
def followers_api(user_id):

    followers = Buddy.query.filter_by(
        buddy_id=user_id
    ).all()

    ids = [
        follower.user_id
        for follower in followers
    ]

    users = User.query.filter(
        User.id.in_(ids)
    ).all() if ids else []


    return success_response(
        "Followers loaded",
        [
            {
                "id": u.id,
                "name": u.full_name,
                "dp": u.user_dp_pic or "default_avatar.png"
            }
            for u in users
        ]
    )


# ==========================================================
# FOLLOWING
# ==========================================================

@api_bp.get("/profile/<int:user_id>/following")
@jwt_required()
def following_api(user_id):

    following = Buddy.query.filter_by(
        user_id=user_id
    ).all()


    ids = [
        f.buddy_id
        for f in following
    ]


    users = User.query.filter(
        User.id.in_(ids)
    ).all() if ids else []


    return success_response(
        "Following loaded",
        [
            {
                "id": u.id,
                "name": u.full_name,
                "dp": u.user_dp_pic or "default_avatar.png"
            }
            for u in users
        ]
    )
@api_bp.put("/profile/me/dp")
@jwt_required()
def update_profile_picture():

    user_id = int(get_jwt_identity())

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    if "user_dp_pic" not in request.files:
        return error_response(
            "Profile picture is required"
        )

    file = request.files["user_dp_pic"]

    if file.filename == "":
        return error_response(
            "No file selected"
        )

    if not allowed_file(file.filename):
        return error_response(
            "Only PNG, JPG, JPEG and WEBP files are allowed."
        )

    try:

        upload_result = cloudinary.uploader.upload(
            file,
            folder="user_dp_pics",
            public_id=f"user_{user.id}",
            overwrite=True,
            resource_type="image"
        )

        user.user_dp_pic = upload_result["secure_url"]

        db.session.commit()

        return success_response(
            "Profile picture updated successfully",
            {
                "user_dp_pic": user.user_dp_pic
            }
        )

    except Exception as e:

        db.session.rollback()

        return error_response(
            str(e),
            500
        )
# ==========================================================
# BUDDY PAGE
# ==========================================================

@api_bp.get("/buddies")
@jwt_required()
def buddies_page_api():

    user_id = int(
        get_jwt_identity()
    )

    Buddy.query.filter_by(
        buddy_id=user_id,
        seen=False
    ).update({
        "seen": True
    })

    db.session.commit()

    return success_response(
        "Buddy page loaded"
    )


# ==========================================================
# MY FOLLOWERS
# ==========================================================

@api_bp.get("/buddies/myfollowers")
@jwt_required()
def myfollowers_api():

    user_id = int(
        get_jwt_identity()
    )

    followers = Buddy.query.filter_by(
        buddy_id=user_id
    ).all()

    ids = [
        buddy.user_id
        for buddy in followers
    ]

    users = User.query.filter(
        User.id.in_(ids)
    ).all() if ids else []

    return success_response(
        "Followers loaded",
        {
            "count": len(users),
            "users": [
                {
                    "id": user.id,
                    "name": user.full_name,
                    "dp": user.user_dp_pic,
                    "bio": user.bio
                }
                for user in users
            ]
        }
    )


# ==========================================================
# USER FOLLOWERS
# ==========================================================

@api_bp.get("/buddies/<int:user_id>/userfollowers")
@jwt_required()
def userfollowers_api(user_id):

    followers = Buddy.query.filter_by(
        buddy_id=user_id
    ).all()

    ids = [
        buddy.user_id
        for buddy in followers
    ]

    users = User.query.filter(
        User.id.in_(ids)
    ).all() if ids else []

    return success_response(
        "Followers loaded",
        [
            {
                "id": user.id,
                "name": user.full_name,
                "dp": user.user_dp_pic,
                "bio": user.bio
            }
            for user in users
        ]
    )


# ==========================================================
# USER FOLLOWING
# ==========================================================

@api_bp.get("/buddies/<int:user_id>/userfollowing")
@jwt_required()
def userfollowing_api(user_id):

    buddies = Buddy.query.filter_by(
        user_id=user_id
    ).all()

    ids = [
        buddy.buddy_id
        for buddy in buddies
    ]

    users = User.query.filter(
        User.id.in_(ids)
    ).all() if ids else []

    return success_response(
        "Following loaded",
        [
            {
                "id": user.id,
                "name": user.full_name,
                "dp": user.user_dp_pic,
                "bio": user.bio
            }
            for user in users
        ]
    )


# ==========================================================
# ADD BUDDY
# ==========================================================

@api_bp.post("/buddies")
@jwt_required()
def add_buddy_api():

    user_id = int(
        get_jwt_identity()
    )

    data = request.get_json(
        silent=True
    )

    if not data:
        return error_response(
            "Invalid request"
        )

    buddy_id = data.get(
        "buddy_id"
    )

    if not buddy_id:
        return error_response(
            "Buddy ID is required"
        )

    buddy_id = int(buddy_id)

    if buddy_id == user_id:
        return error_response(
            "Cannot add yourself"
        )

    existing = Buddy.query.filter_by(
        user_id=user_id,
        buddy_id=buddy_id
    ).first()

    if existing:
        return error_response(
            "Already buddies"
        )

    buddy = Buddy(
        user_id=user_id,
        buddy_id=buddy_id,
        seen=False
    )

    db.session.add(buddy)

    create_buddy_milestone(
        user_id
    )

    db.session.commit()

    return success_response(
        "Buddy added successfully"
    )


# ==========================================================
# USERS TO ADD
# ==========================================================

@api_bp.get("/buddies/suggestions")
@jwt_required()
def users_to_add_api():

    user_id = int(
        get_jwt_identity()
    )

    my_buddies = Buddy.query.filter_by(
        user_id=user_id
    ).all()

    my_ids = [
        buddy.buddy_id
        for buddy in my_buddies
    ]

    users = User.query.filter(
        User.id != user_id,
        ~User.id.in_(my_ids)
    ).all()

    return success_response(
        "Users loaded",
        {
            "count": len(users),
            "users": [
                {
                    "id": user.id,
                    "name": user.full_name,
                    "dp": user.user_dp_pic or "default_avatar.png",
                    "is_online": user.is_online,
                    "last_seen": user.last_seen
                }
                for user in users
            ]
        }
    )
# ==========================================================
# MY FOLLOWING
# ==========================================================

@api_bp.get("/buddies/myfollowing")
@jwt_required()
def myfollowing_api():

    user_id = int(
        get_jwt_identity()
    )

    buddies = Buddy.query.filter_by(
        user_id=user_id
    ).all()

    ids = [
        buddy.buddy_id
        for buddy in buddies
    ]

    users = User.query.filter(
        User.id.in_(ids)
    ).all() if ids else []

    return success_response(
        "Following loaded",
        {
            "count": len(users),
            "users": [
                {
                    "id": user.id,
                    "name": user.full_name,
                    "bio": user.bio,
                    "dp": user.user_dp_pic or "default_avatar.png",
                    "is_online": user.is_online,
                    "last_seen": user.last_seen
                }
                for user in users
            ]
        }
    )


# ==========================================================
# USER STATS
# ==========================================================

@api_bp.get("/buddies/<int:user_id>/stats")
@jwt_required()
def user_stats_api(user_id):

    followers = Buddy.query.filter_by(
        buddy_id=user_id
    ).count()

    following = Buddy.query.filter_by(
        user_id=user_id
    ).count()

    posts = Post.query.filter_by(
        user_id=user_id
    ).count()

    return success_response(
        "User statistics loaded",
        {
            "followers": followers,
            "following": following,
            "posts": posts
        }
    )


# ==========================================================
# USER INFO
# ==========================================================

@api_bp.get("/buddies/<int:user_id>/info")
@jwt_required()
def userinfo_api(user_id):

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    return success_response(
        "User information loaded",
        {
            "id": user.id,
            "name": user.full_name,
            "dp": user.user_dp_pic or "default_avatar.png",
            "is_online": user.is_online,
            "last_seen": user.last_seen
        }
    )


# ==========================================================
# MUTUAL BUDDIES
# ==========================================================

@api_bp.get("/buddies/mutual")
@jwt_required()
def mutual_buddies_api():

    user_id = int(
        get_jwt_identity()
    )

    my = Buddy.query.filter_by(
        user_id=user_id
    ).all()

    my_ids = {
        buddy.buddy_id
        for buddy in my
    }

    added_me = Buddy.query.filter_by(
        buddy_id=user_id
    ).all()

    added_me_ids = {
        buddy.user_id
        for buddy in added_me
    }

    mutual_ids = my_ids.intersection(
        added_me_ids
    )

    users = User.query.filter(
        User.id.in_(mutual_ids)
    ).all() if mutual_ids else []

    return success_response(
        "Mutual buddies loaded",
        [
            {
                "id": user.id,
                "name": user.full_name,
                "dp": user.user_dp_pic
            }
            for user in users
        ]
    )


# ==========================================================
# BUDDY NOTIFICATION COUNT
# ==========================================================

@api_bp.get("/buddies/count")
@jwt_required()
def buddy_count_api():

    user_id = int(
        get_jwt_identity()
    )

    count = Buddy.query.filter_by(
        buddy_id=user_id,
        seen=False
    ).count()

    return success_response(
        "Buddy count loaded",
        {
            "count": count
        }
    )
# ==========================================================
# SEARCH USERS
# ==========================================================

@api_bp.post("/buddies/search")
@jwt_required()
def search_buddies_api():

    current_user_id = int(
        get_jwt_identity()
    )

    data = request.get_json(
        silent=True
    )

    if not data:
        return error_response(
            "Invalid request"
        )

    buddy_name = str(
        data.get(
            "buddy_name",
            ""
        )
    ).strip()

    if not buddy_name:
        return error_response(
            "User name is required"
        )

    # ======================================================
    # SEARCH THE ENTIRE USER TABLE
    #
    # This is NOT limited to:
    # - buddies
    # - followers
    # - following
    # - suggestions
    #
    # It searches every registered user.
    # ======================================================

    users = User.query.filter(
        User.id != current_user_id,
        User.full_name.ilike(
            f"%{buddy_name}%"
        )
    ).order_by(
        User.full_name.asc()
    ).all()

    # ======================================================
    # RETURN ALL MATCHES
    # ======================================================

    return success_response(
        "Search completed",
        {
            "count": len(users),

            "users": [
                {
                    "id": user.id,

                    "name": user.full_name,

                    "dp":
                        user.user_dp_pic
                        or "default_avatar.png",

                    "bio":
                        user.bio or "",

                    "is_online":
                        user.is_online,

                    "last_seen":
                        user.last_seen
                }

                for user in users
            ]
        }
    )

# ==========================================================
# MY BUDDIES
# ==========================================================

@api_bp.get("/buddies/my")
@jwt_required()
def my_buddies_api():

    user_id = int(
        get_jwt_identity()
    )

    my_buddies = Buddy.query.filter_by(
        user_id=user_id
    ).all()

    my_ids = {
        buddy.buddy_id
        for buddy in my_buddies
    }

    added_me = Buddy.query.filter_by(
        buddy_id=user_id
    ).all()

    added_me_ids = {
        buddy.user_id
        for buddy in added_me
    }

    all_ids = my_ids.union(
        added_me_ids
    )

    users = User.query.filter(
        User.id.in_(all_ids)
    ).all() if all_ids else []

    result = []

    for user in users:

        result.append(
            {
                "id": user.id,
                "name": user.full_name,
                "dp": user.user_dp_pic or "default_avatar.png",
                "is_mutual": (
                    user.id in my_ids
                    and user.id in added_me_ids
                )
            }
        )

    return success_response(
        "My buddies loaded",
        result
    )
# ==========================================================
# MY WALLET
# ==========================================================

@api_bp.get("/wallet")
@jwt_required()
def wallet_api():

    user_id = int(
        get_jwt_identity()
    )

    wallet = Wallet.query.filter_by(
        user_id=user_id
    ).first()

    if not wallet:

        wallet = Wallet(
            user_id=user_id,
            balance=0.0
        )

        db.session.add(wallet)
        db.session.commit()

    return success_response(
        "Wallet loaded",
        {
            "balance": wallet.balance
        }
    )


# ==========================================================
# WALLET PAGE
# ==========================================================

@api_bp.get("/wallet/home")
@jwt_required()
def wallet_page_api():

    user_id = int(
        get_jwt_identity()
    )

    Earning.query.filter_by(
        user_id=user_id,
        seen=False
    ).update({
        "seen": True
    })

    db.session.commit()

    return success_response(
        "Wallet page loaded"
    )


# ==========================================================
# WALLET NOTIFICATION COUNT
# ==========================================================

@api_bp.get("/wallet/count")
@jwt_required()
def wallet_count_api():

    user_id = int(
        get_jwt_identity()
    )

    count = Earning.query.filter_by(
        user_id=user_id,
        seen=False
    ).count()

    return success_response(
        "Wallet count loaded",
        {
            "count": count
        }
    )


# ==========================================================
# EARNINGS
# ==========================================================

@api_bp.get("/wallet/earnings")
@jwt_required()
def earnings_api():

    user_id = int(
        get_jwt_identity()
    )

    rows = Earning.query.filter_by(
        user_id=user_id
    ).order_by(
        Earning.created_at.desc()
    ).limit(
        20
    ).all()

    return success_response(
        "Earnings loaded",
        [
            {
                "amount": row.amount,
                "date": (
                    row.created_at.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                    if row.created_at else None
                )
            }
            for row in rows
        ]
    )

# ==========================================================
# COMPLETE PAYPAL DEPOSIT
# ==========================================================

def capture_paypal_deposit(order_id):
    """
    Capture a PayPal order and credit the associated wallet.

    The DepositTransaction already contains the user_id,
    amount and PayPal order ID, so this function does not
    require a Flask session or JWT.
    """

    transaction = DepositTransaction.query.filter_by(
        paypal_order_id=order_id
    ).first()

    if not transaction:
        return {
            "success": False,
            "error": "Deposit transaction not found.",
            "status_code": 404
        }

    # ------------------------------------------------------
    # ALREADY PROCESSED
    # ------------------------------------------------------

    if transaction.status == "success":

        wallet = Wallet.query.filter_by(
            user_id=transaction.user_id
        ).first()

        return {
            "success": True,
            "already_processed": True,
            "order_id": order_id,
            "amount": transaction.amount,
            "balance": (
                wallet.balance
                if wallet
                else 0.0
            )
        }

    # ------------------------------------------------------
    # CAPTURE PAYPAL ORDER
    # ------------------------------------------------------

    try:
        token = paypal_access_token()

        response = requests.post(
            f"{paypal_base_url()}/v2/checkout/orders/{order_id}/capture",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json"
            },
            timeout=30
        )

    except requests.RequestException as e:

        current_app.logger.exception(
            "PayPal capture request failed for %s",
            order_id
        )

        return {
            "success": False,
            "error": "Unable to contact PayPal.",
            "status_code": 502
        }

    # ------------------------------------------------------
    # PAYPAL CAPTURE FAILED
    # ------------------------------------------------------

    if response.status_code not in (
        200,
        201
    ):

        try:
            paypal_error = response.json()
        except Exception:
            paypal_error = response.text

        current_app.logger.error(
            "PayPal capture failed for %s: %s",
            order_id,
            paypal_error
        )

        return {
            "success": False,
            "error": f"PayPal capture failed: {paypal_error}",
            "status_code": 400
        }

    capture = response.json()

    # ------------------------------------------------------
    # VERIFY PAYMENT STATUS
    # ------------------------------------------------------

    if capture.get("status") != "COMPLETED":

        transaction.status = "failed"
        db.session.commit()

        return {
            "success": False,
            "error": "PayPal payment was not completed.",
            "status_code": 400
        }

    # ------------------------------------------------------
    # FIND / CREATE WALLET
    # ------------------------------------------------------

    wallet = Wallet.query.filter_by(
        user_id=transaction.user_id
    ).first()

    if not wallet:

        wallet = Wallet(
            user_id=transaction.user_id,
            balance=0.0
        )

        db.session.add(wallet)

    # ------------------------------------------------------
    # CREDIT WALLET
    # ------------------------------------------------------

    wallet.balance += transaction.amount

    transaction.status = "success"

    db.session.commit()

    return {
        "success": True,
        "already_processed": False,
        "order_id": order_id,
        "amount": transaction.amount,
        "balance": wallet.balance
    }


# ==========================================================
# PAYPAL HELPERS
# ==========================================================

import base64
import requests

def paypal_base_url():
    if current_app.config["PAYPAL_MODE"] == "sandbox":
        return "https://api-m.sandbox.paypal.com"
    return "https://api-m.paypal.com"

def paypal_access_token():

    credentials = (
        f'{current_app.config["PAYPAL_CLIENT_ID"]}:'
        f'{current_app.config["PAYPAL_CLIENT_SECRET"]}'
    )

    encoded = base64.b64encode(
        credentials.encode()
    ).decode()

    try:

        response = requests.post(
            f"{paypal_base_url()}/v1/oauth2/token",
            headers={
                "Authorization": f"Basic {encoded}",
                "Accept": "application/json",
                "Accept-Language": "en_US"
            },
            data={
                "grant_type": "client_credentials"
            },
            timeout=30
        )

    except requests.RequestException as e:

        current_app.logger.exception(
            "PayPal OAuth request failed"
        )

        raise

    if response.status_code != 200:

        try:
            paypal_error = response.json()
        except Exception:
            paypal_error = response.text

        current_app.logger.error(
            "PayPal OAuth failed: %s",
            paypal_error
        )

        raise RuntimeError(
            f"PayPal authentication failed: {paypal_error}"
        )

    data = response.json()

    access_token = data.get("access_token")

    if not access_token:

        current_app.logger.error(
            "PayPal OAuth response missing access token: %s",
            data
        )

        raise RuntimeError(
            "PayPal access token was not returned."
        )

    return access_token
# ==========================================================
# NATIVE APP - CREATE PAYPAL DEPOSIT
# ==========================================================

@api_bp.post("/wallet/deposit")
@jwt_required()
def deposit_api():

    user_id = int(
        get_jwt_identity()
    )

    data = request.get_json(
        silent=True
    )

    if not data:
        return error_response(
            "Invalid request"
        )

    try:
        amount = float(
            data.get("amount", 0)
        )

    except Exception:
        return error_response(
            "Invalid amount"
        )

    if amount <= 0:
        return error_response(
            "Amount must be greater than zero."
        )

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    # ------------------------------------------------------
    # CREATE PAYPAL ORDER
    # ------------------------------------------------------

    try:
        

        token = paypal_access_token()

        payload = {
            "intent": "CAPTURE",

            "purchase_units": [
                {
                    "amount": {
                        "currency_code": "USD",
                        "value": f"{amount:.2f}"
                    }
                }
            ],

            "application_context": {

                "brand_name": "Nonimas",

                "landing_page": "LOGIN",

                "user_action": "PAY_NOW",

                "return_url": url_for(
                    "api.paypal_return",
                    _external=True
                ),

                "cancel_url": url_for(
                    "api.paypal_cancel",
                    _external=True
                )
            }
        }
    
    

        current_app.logger.info(
            "Creating PayPal order for user=%s amount=%s",
             user_id,
            amount
        )

        response = requests.post(
            f"{paypal_base_url()}/v2/checkout/orders",

            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json"
            },

            json=payload,

            timeout=30
        )

    except requests.RequestException as e:

        current_app.logger.exception(
            "PayPal request failed"
        )

        return error_response(
            "Unable to contact PayPal.",
            502
        )

    except Exception as e:

        current_app.logger.exception(
            "Unexpected PayPal deposit error"
        )

        return error_response(
            str(e),
            500
        )
    

    # ------------------------------------------------------
    # PAYPAL ORDER CREATION FAILED
    # ------------------------------------------------------

    if response.status_code not in (
        200,
        201
    ):

        try:
            paypal_error = response.json()
        except Exception:
            paypal_error = response.text

        current_app.logger.error(
            "PayPal order creation failed: %s",
            paypal_error
        )

        return error_response(
            "Unable to create PayPal order.",
            500
        )

    order = response.json()

    order_id = order.get("id")

    if not order_id:
        current_app.logger.error(
            "PayPal response did not contain order ID: %s",
            order
        )

        return error_response(
            "Invalid PayPal response.",
            500
        )

    # ------------------------------------------------------
    # FIND APPROVAL URL
    # ------------------------------------------------------

    approval_url = None

    for link in order.get(
        "links",
        []
    ):

        if link.get("rel") == "approve":

            approval_url = link.get(
                "href"
            )

            break

    if not approval_url:

        current_app.logger.error(
            "PayPal approval URL missing: %s",
            order
        )

        return error_response(
            "PayPal approval link was not returned.",
            500
        )

    # ------------------------------------------------------
    # SAVE PENDING TRANSACTION
    # ------------------------------------------------------

    transaction = DepositTransaction(

        user_id=user_id,

        amount=amount,

        paypal_order_id=order_id,

        status="pending"
    )

    db.session.add(
        transaction
    )

    db.session.commit()

    # ------------------------------------------------------
    # RETURN TO NATIVE APP
    # ------------------------------------------------------

    return success_response(

        "PayPal order created",

        {
            "order_id": order_id,
            "approval_url": approval_url
        }
    )
# ==========================================================
# OPTIONAL: BACKWARD-COMPATIBLE VERIFY
# ==========================================================

@api_bp.post("/wallet/deposit/verify")
@jwt_required()
def verify_deposit_api():

    user_id = int(
        get_jwt_identity()
    )

    data = request.get_json(
        silent=True
    )

    if not data:
        return error_response(
            "Invalid request"
        )

    order_id = data.get(
        "order_id"
    )

    if not order_id:
        return error_response(
            "Order ID is required"
        )

    transaction = DepositTransaction.query.filter_by(
        paypal_order_id=order_id
    ).first()

    if not transaction:
        return error_response(
            "Transaction not found",
            404
        )

    # Keep JWT ownership protection
    if transaction.user_id != user_id:
        return error_response(
            "Unauthorized",
            403
        )

    result = capture_paypal_deposit(
        order_id
    )

    if not result["success"]:

        return error_response(
            result["error"],
            result.get(
                "status_code",
                400
            )
        )

    return success_response(

        "Deposit completed successfully",

        {
            "order_id": result["order_id"],
            "amount": result["amount"],
            "balance": result["balance"]
        }
    )



@api_bp.get("/wallet/paypal/return")
def paypal_return():

    # PayPal returns the order ID as "token"
    order_id = request.args.get("token")

    if not order_id:
        return redirect(
            "nonimas://paypal-return?status=failed"
        )

    current_app.logger.info(
        "PayPal returned successfully for order %s",
        order_id
    )

    # ------------------------------------------------------
    # CAPTURE + CREDIT WALLET
    # ------------------------------------------------------

    result = capture_paypal_deposit(
        order_id
    )

    if not result["success"]:

        current_app.logger.error(
            "PayPal deposit failed for %s: %s",
            order_id,
            result["error"]
        )

        return redirect(
            "nonimas://paypal-return"
            "?status=failed"
            f"&order_id={order_id}"
        )

    # ------------------------------------------------------
    # SUCCESS
    # ------------------------------------------------------

    current_app.logger.info(
        "Deposit completed successfully for order %s",
        order_id
    )

    return redirect(
        "nonimas://paypal-return"
        "?status=success"
        f"&order_id={order_id}"
    )
# ==========================================================
# NATIVE PAYPAL CANCEL
# ==========================================================
@api_bp.get("/wallet/paypal/cancel")
def paypal_cancel():

    order_id = request.args.get("token")

    current_app.logger.info(
        "PayPal payment cancelled. Order: %s",
        order_id
    )

    if order_id:

        transaction = DepositTransaction.query.filter_by(
            paypal_order_id=order_id
        ).first()

        if transaction:

            if transaction.status == "pending":

                transaction.status = "cancelled"

                db.session.commit()

    return redirect(
        "nonimas://paypal-return"
        "?status=cancelled"
    )
# ==========================================================
# WITHDRAW PAGE
# ==========================================================

@api_bp.get("/wallet/withdraw")
@jwt_required()
def withdraw_page_api():

    user_id = int(
        get_jwt_identity()
    )

    wallet = Wallet.query.filter_by(
        user_id=user_id
    ).first()

    withdrawals = WithdrawalRequest.query.filter_by(
        user_id=user_id
    ).order_by(
        WithdrawalRequest.created_at.desc()
    ).all()

    return success_response(
        "Withdrawal information loaded",
        {
            "wallet": {
                "balance": (
                    wallet.balance
                    if wallet
                    else 0.0
                )
            },
            "withdrawals": [
                {
                    "id": withdrawal.id,
                    "amount": withdrawal.amount,
                    "account_name": withdrawal.account_name,
                    "bank_name": withdrawal.bank_name,
                    "phone_number": withdrawal.phone_number,
                    "paypal_email": withdrawal.paypal_email,
                    "method": withdrawal.method,
                    "account_number": withdrawal.account_number,
                    "status": withdrawal.status,
                    "created_at": (
                        withdrawal.created_at.strftime(
                            "%Y-%m-%d %H:%M"
                        )
                        if withdrawal.created_at
                        else None
                    ),
                    "processed_at": (
                        withdrawal.processed_at.strftime(
                            "%Y-%m-%d %H:%M"
                        )
                        if withdrawal.processed_at
                        else None
                    )
                }
                for withdrawal in withdrawals
            ]
        }
    )

# ==========================================================
# REQUEST WITHDRAWAL
# ==========================================================

@api_bp.post("/wallet/withdraw")
@jwt_required()
def request_withdrawal_api():

    user_id = int(
        get_jwt_identity()
    )

    data = request.get_json(
        silent=True
    )

    if not data:
        return error_response(
            "Invalid request"
        )

    # ------------------------------------------------------
    # AMOUNT
    # ------------------------------------------------------

    try:

        amount = float(
            data.get(
                "amount",
                0
            )
        )

    except Exception:

        return error_response(
            "Invalid amount"
        )

    if amount <= 0:

        return error_response(
            "Invalid amount"
        )

    # ------------------------------------------------------
    # WALLET
    # ------------------------------------------------------

    wallet = Wallet.query.filter_by(
        user_id=user_id
    ).first()

    if not wallet:

        return error_response(
            "Wallet not found",
            404
        )

    if wallet.balance < amount:

        return error_response(
            "Insufficient balance"
        )

    # ------------------------------------------------------
    # WITHDRAWAL METHOD
    # ------------------------------------------------------

    method = (
        data.get("method")
        or "bank"
    ).strip().lower()

    if method not in (
        "bank",
        "paypal"
    ):

        return error_response(
            "Invalid withdrawal method. "
            "Choose bank or paypal."
        )

    # ======================================================
    # BANK WITHDRAWAL
    # ======================================================

    if method == "bank":

        bank_name = (
            data.get("bank_name")
            or ""
        ).strip()

        account_name = (
            data.get("account_name")
            or ""
        ).strip()

        account_number = (
            data.get("account_number")
            or ""
        ).strip()

        if not bank_name:

            return error_response(
                "Bank name is required."
            )

        if not account_name:

            return error_response(
                "Account name is required."
            )

        if not account_number:

            return error_response(
                "Account number is required."
            )

        withdrawal = WithdrawalRequest(

            user_id=user_id,

            amount=amount,

            method="bank",

            bank_name=bank_name,

            account_name=account_name,

            account_number=account_number,

            paypal_email=None,

            phone_number=None
        )

    # ======================================================
    # PAYPAL WITHDRAWAL
    # ======================================================

    else:

        paypal_email = (
            data.get("paypal_email")
            or ""
        ).strip()

        phone_number = (
            data.get("phone_number")
            or ""
        ).strip()

        if not paypal_email:

            return error_response(
                "PayPal email is required."
            )

        if not phone_number:

            return error_response(
                "PayPal phone number is required."
            )

        withdrawal = WithdrawalRequest(

            user_id=user_id,

            amount=amount,

            method="paypal",

            bank_name=None,

            account_name=None,

            account_number=None,

            paypal_email=paypal_email,

            phone_number=phone_number
        )

    # ------------------------------------------------------
    # SAVE WITHDRAWAL
    # ------------------------------------------------------

    db.session.add(
        withdrawal
    )

    db.session.commit()

    return success_response(

        "Withdrawal request submitted successfully",

        {
            "withdrawal_id": withdrawal.id,

            "method": withdrawal.method,

            "amount": withdrawal.amount,

            "status": withdrawal.status
        },

        201
    )

# ==========================================================
# CHAT
# ==========================================================
@api_bp.get("/chat")
@jwt_required()
def get_chats():
    user_id = int(get_jwt_identity())
    cleared_chats = ChatClear.query.filter_by(
        user_id=user_id
    ).all()

    cleared_user_ids = {
        clear.other_user_id
        for clear in cleared_chats
    }

    outgoing = Buddy.query.filter_by(user_id=user_id).all()
    incoming = Buddy.query.filter_by(buddy_id=user_id).all()

    buddy_ids = {buddy.buddy_id for buddy in outgoing}
    buddy_ids.update(buddy.user_id for buddy in incoming)

    if not buddy_ids:
        return success_response("Chats loaded", {"chats": []})

    users = User.query.filter(User.id.in_(buddy_ids)).all()

    chats = []

    for other_user in users:
        if other_user.id in cleared_user_ids:
            continue

        # Get all messages between the two users,
        # newest first.
        conversation_messages = (
            ChatMessage.query
            .filter(
                (
                    (ChatMessage.sender_id == user_id) &
                    (ChatMessage.receiver_id == other_user.id)
                )
                |
                (
                    (ChatMessage.sender_id == other_user.id) &
                    (ChatMessage.receiver_id == user_id)
                )
            )
            .order_by(ChatMessage.created_at.desc())
            .all()
        )

        # Find the newest message that is still visible to me.
        latest_message = None

        for candidate in conversation_messages:

            # Message sent by me
            if candidate.sender_id == user_id:
                if candidate.deleted_for_sender:
                    continue

            # Message received from the other user
            else:
                if candidate.deleted_for_receiver:
                    continue

            latest_message = candidate
            break

        last_message = ""
        last_message_time = ""
        latest_timestamp = None

        if latest_message:

            last_message = latest_message.message or ""

            if latest_message.media_url:
                if latest_message.media_type == "image":
                    last_message = "📷 Photo"
                elif latest_message.media_type == "video":
                    last_message = "🎥 Video"
                elif latest_message.media_type == "audio":
                    last_message = "🎤 Voice note"
                elif latest_message.media_type in ("pdf", "doc", "document"):
                    last_message = "📎 Document"

            if latest_message.created_at:
                latest_timestamp = latest_message.created_at
                last_message_time = format_utc_timestamp(
                    latest_message.created_at
                )
        unread_count = (
            ChatMessage.query
            .filter(
                ChatMessage.sender_id == other_user.id,
                ChatMessage.receiver_id == user_id,
                ChatMessage.is_read == False,
                ChatMessage.deleted_for_receiver == False
            )
            .count()
        )

        chats.append({
            "id": other_user.id,
            "name": other_user.full_name,
            "avatar": other_user.user_dp_pic or "default_avatar.png",
            "online": bool(other_user.is_online),
            "typing": False,
            "last_seen": (
                format_utc_timestamp(other_user.last_seen)
                if other_user.last_seen
                else ""
            ),
            "last_message": last_message,
            "last_message_time": last_message_time,
            "latest_message_at": (
                format_utc_timestamp(latest_message.created_at)
                if latest_message and latest_message.created_at
                else None
            ),
            "_latest_timestamp": latest_timestamp,
            "unread_count": unread_count
        })

    # =========================================================
    # NEWEST CONVERSATION FIRST
    # =========================================================
    chats.sort(
        key=lambda chat: (
            chat["_latest_timestamp"]
            if chat["_latest_timestamp"]
            else datetime.min
        ),
        reverse=True
    )

    # Remove internal sorting field
    for chat in chats:
        chat.pop("_latest_timestamp", None)

    return success_response(
        "Chats loaded",
        {
            "chats": chats
        }
    )
@api_bp.get("/chat/messages/<int:other_user>")
@jwt_required()
def get_messages(other_user):

    user_id = int(get_jwt_identity())

    other = User.query.get(other_user)

    if not other:
        return error_response(
            "User not found",
            404
        )

    messages = ChatMessage.query.filter(
        (
            (ChatMessage.sender_id == user_id) &
            (ChatMessage.receiver_id == other_user) &
            (ChatMessage.deleted_for_sender == False)
        )
        |
        (
            (ChatMessage.sender_id == other_user) &
            (ChatMessage.receiver_id == user_id) &
            (ChatMessage.deleted_for_receiver == False) &
            (ChatMessage.message_type != "call")
        )
    ).order_by(
        ChatMessage.created_at.asc()
    ).all()

    unread_messages = []

    for message in messages:

        if (
            message.receiver_id == user_id
            and not message.is_read
        ):
            message.is_read = True
            unread_messages.append(message.id)

    db.session.commit()

    if unread_messages:

        mqtt_service.publish(
            mqtt_service.user_topic(other_user),
            { 
                "type": "messages_read",
                "message_ids": unread_messages,
                "reader": user_id,
                "conversation_id": other_user
            }
        )

    return success_response(
        "Messages retrieved successfully",
        {
            "messages": [

                {
                    "id":
                        message.id,

                    "chat_id":
                        other_user,

                    "sender":
                        message.sender_id,

                    "receiver":
                        message.receiver_id,

                    "message":
                        message.message,
                    "media_url": message.media_url,
                    "media_type": message.media_type,
                    "file_name": message.file_name,
                    "mime_type": message.mime_type,
                    "created_at": format_utc_timestamp(
                        message.created_at
                    ),

                    "is_read":
                        message.is_read,

                    "delivered":
                        True,

                    "edited":
                        message.edited,

                    "deleted":
                        False
                }

                for message in messages
            ]
        }
    )
@api_bp.post("/chat/send")
@jwt_required()
def send_message():

    try:

        user_id = int(get_jwt_identity())

        receiver_id = request.form.get("receiver_id")

        if not receiver_id:
            return error_response("Receiver ID is required")

        try:
            receiver_id = int(receiver_id)
        except ValueError:
            return error_response("Invalid receiver ID")

        receiver = User.query.get(receiver_id)

        if not receiver:
            return error_response(
                "Receiver not found",
                404
            )
        # ------------------------------------------------------
        # A new message starts a new visible conversation.
        # Remove previous "cleared for everyone" markers.
        # ------------------------------------------------------

        ChatClear.query.filter(
            (
                (ChatClear.user_id == user_id) &
                (ChatClear.other_user_id == receiver_id)
            )
            |
            (
                (ChatClear.user_id == receiver_id) &
                (ChatClear.other_user_id == user_id)
            )
        ).delete(
            synchronize_session=False
        )

        text = request.form.get(
            "message",
            ""
        ).strip()

        file = request.files.get("file")

        media_url = None
        media_type = None
        file_name = None
        mime_type = None

        if file and file.filename:

            original_filename = secure_filename(file.filename)

            extension = os.path.splitext(original_filename)[1].lower()

            mime = (file.mimetype or "").lower()
            file_name = original_filename
            if not mime or mime == "application/octet-stream":
                mime, _ =mimetypes.guess_type(original_filename)
            mime_type = mime or "application/octet-stream"
            #document upload
            if extension in (".pdf", ".doc", ".docx"):
                public_id = (
                    f"chat_documents/"
                    f"{uuid.uuid4().hex}_{original_filename}"
                )
                uploaded = cloudinary.uploader.upload(
                    file,
                    resource_type="raw",
                    public_id=public_id
                )
                media_type = "pdf" if extension == ".pdf" else "doc"
            else:
                uploaded = cloudinary.uploader.upload(
                    file,
                    resource_type="auto"
                )
                if mime_type.startswith("image/"):
                    media_type = "image"
                elif mime_type.startswith("video/"):
                    media_type = "video"
                elif mime_type.startswith("audio/"):
                    media_type = "audio"
                else:
                    media_type = "doc"
            media_url = uploaded.get("secure_url")
            if not media_url:
                raise Exception("Cloudinary upload failed")

        if not text and not media_url:
            return error_response("Empty message")

        message = ChatMessage(
            sender_id=user_id,
            receiver_id=receiver_id,
            message=text,
            media_url=media_url,
            media_type=media_type,
            file_name=file_name,
            mime_type=mime_type
        )

        db.session.add(message)
        db.session.commit()
        try:
            sender = User.query.get(user_id)

            notification_text = (
                message.message.strip()
                if message.message and message.message.strip()
                else "Sent you an attachment"
            )

            if message.media_url and not (
                message.message and message.message.strip()
            ):
                notification_text = "Sent you an attachment"

            send_chat_message_notification(
                receiver_id=receiver_id,
                sender_id=user_id,
                sender_name=(
                    sender.full_name
                    if sender and sender.full_name
                    else "Nonimas user"
                ),
                message_text=notification_text[:200],
                message_id=message.id
            )

        except Exception as e:
            print(f"FCM chat notification error: {e}")
        payload = {
            "type": "new_message",
            "id": message.id,
            "message_id": message.id,
            "sender_id": user_id,
            "receiver_id": receiver_id,
            "message": message.message or "",
            "media_url": message.media_url,
            "media_type": message.media_type,
            "file_name": message.file_name,
            "mime_type": message.mime_type,
            "created_at": format_utc_timestamp(
                message.created_at
            ),
            "is_read": message.is_read,
            "delivered": True,
            "edited": False,

        }

        mqtt_service.publish(
            mqtt_service.user_topic(receiver_id),
            {
                "type": "new_message",
                **payload
            }
        )
        mqtt_service.publish(
            
            mqtt_service.user_topic(user_id),
            {
                "type": "new_message",
                **payload
            }
        )

        return success_response(
            "Message sent successfully",
            {
                "message_id": message.id,
                "sender_id": message.sender_id,
                "receiver_id": message.receiver_id,
                "message": message.message,
                "media_url": message.media_url,
                "media_type": message.media_type,
                "file_name": message.file_name,
                "mime_type": message.mime_type,
                "created_at": format_utc_timestamp(
                    message.created_at
                )
            }
        )

    except Exception as e:

        print("SEND MESSAGE ERROR:", e)

        return error_response(
            str(e),
            500
        )


@api_bp.get("/chat/status/<int:user_id>")
@jwt_required()
def user_status(user_id):

    user = User.query.get(user_id)

    if not user:
        return error_response(
            "User not found",
            404
        )

    return success_response(
        "User status retrieved",
        {
            "online": bool(user.is_online),
            "last_seen": (
                format_utc_timestamp(user.last_seen)
                if user.last_seen
                else None
            )
        }
    )
@api_bp.put("/chat/messages/<int:message_id>/edit")
@jwt_required()
def edit_message(message_id):

    user_id = int(get_jwt_identity())

    data = request.get_json(silent=True) or {}

    new_text = data.get("message")

    if not isinstance(new_text, str):

        return error_response(
            "Message text is required"
        )

    new_text = new_text.strip()

    if not new_text:

        return error_response(
            "Message cannot be empty"
        )

    message = ChatMessage.query.get(message_id)

    if not message:

        return error_response(
            "Message not found",
            404
        )

    # Only the original sender can edit.
    if message.sender_id != user_id:

        return error_response(
            "Only the sender can edit this message",
            403
        )

    # Do not edit deleted messages.
    if message.deleted_for_sender or message.deleted_for_receiver:

        return error_response(
            "This message can no longer be edited",
            400
        )

    # Restrict editing to ordinary text messages.
    if message.message_type == "call" or message.media_url:

        return error_response(
            "Only text messages can be edited",
            400
        )

    message.message = new_text
    message.edited = True

    db.session.commit()

    payload = {
        "type": "message_edited",
        "message_id": message.id,
        "sender_id": message.sender_id,
        "receiver_id": message.receiver_id,
        "message": message.message,
        "edited": True
    }

    # Notify both participants.
    mqtt_service.publish(
        mqtt_service.user_topic(message.sender_id),
        payload
    )

    mqtt_service.publish(
        mqtt_service.user_topic(message.receiver_id),
        payload
    )

    return success_response(
        "Message edited successfully",
        {
            "message_id": message.id,
            "message": message.message,
            "edited": True
        }
    )
@api_bp.post("/chat/messages/<int:message_id>/delete-for-me")
@jwt_required()
def delete_message_for_me(message_id):

    user_id = int(get_jwt_identity())

    message = ChatMessage.query.get(message_id)

    if not message:
        return error_response("Message not found", 404)

    # Determine which side of the conversation is requesting deletion.
    if message.sender_id == user_id:

        message.deleted_for_sender = True

    elif message.receiver_id == user_id:

        message.deleted_for_receiver = True

    else:

        return error_response(
            "You are not part of this conversation",
            403
        )

    db.session.commit()

    mqtt_service.publish(
        mqtt_service.user_topic(user_id),
        {
            "type": "message_deleted_for_me",
            "message_id": message.id,
            "user_id": user_id
        }
    )

    return success_response(
        "Message deleted for you",
        {
            "message_id": message.id
        }
    )
@api_bp.post("/chat/messages/<int:message_id>/delete-for-everyone")
@jwt_required()
def delete_message_for_everyone(message_id):

    user_id = int(get_jwt_identity())

    message = ChatMessage.query.get(message_id)

    if not message:
        return error_response("Message not found", 404)

    # Only the original sender can delete for everyone.
    if message.sender_id != user_id:

        return error_response(
            "Only the sender can delete this message for everyone",
            403
        )

    # Do not allow deleting call-history records.
    if message.message_type == "call":

        return error_response(
            "Call history messages cannot be deleted this way",
            400
        )

    message.deleted_for_sender = True
    message.deleted_for_receiver = True

    db.session.commit()

    payload = {
        "type": "message_deleted_for_everyone",
        "message_id": message.id,
        "sender_id": message.sender_id,
        "receiver_id": message.receiver_id
    }

    # Notify sender.
    mqtt_service.publish(
        mqtt_service.user_topic(message.sender_id),
        payload
    )

    # Notify receiver.
    mqtt_service.publish(
        mqtt_service.user_topic(message.receiver_id),
        payload
    )

    return success_response(
        "Message deleted for everyone",
        {
            "message_id": message.id
        }
    )
@api_bp.post("/chat/message")
@jwt_required()
def delete_message():

    data = request.get_json(silent=True)

    if not data:
        return error_response("Invalid request")

    message_id = data.get("message_id")

    if not message_id:
        return error_response("Message ID is required")

    user_id = int(get_jwt_identity())

    message = ChatMessage.query.get(message_id)

    if not message:
        return error_response(
            "Message not found",
            404
        )

    if message.sender_id != user_id:
        return error_response(
            "Unauthorized",
            403
        )

    db.session.delete(message)
    db.session.commit()

    return success_response(
        "Message deleted successfully"
    )
@api_bp.post("/chat/clear")
@jwt_required()
def clear_chat():

    user_id = int(
        get_jwt_identity()
    )

    data = request.get_json(
        silent=True
    ) or {}

    other_user = data.get(
        "other_user"
    )

    if not other_user:
        return error_response(
            "Other user is required"
        )

    other_user = int(other_user)

    messages = ChatMessage.query.filter(
        (
            (ChatMessage.sender_id == user_id) &
            (ChatMessage.receiver_id == other_user)
        )
        |
        (
            (ChatMessage.sender_id == other_user) &
            (ChatMessage.receiver_id == user_id)
        )
    ).all()

    for message in messages:

        if message.sender_id == user_id:
            message.deleted_for_sender = True

        else:
            message.deleted_for_receiver = True

    db.session.commit()

    mqtt_service.publish(
        mqtt_service.user_topic(user_id),
        {
            "type": "chat_cleared_for_me",
            "user_id": user_id
        }
    )


    return success_response(
        "Chat deleted for you"
    )
@api_bp.post("/chat/clear-everyone")
@jwt_required()
def clear_chat_everyone():
    user_id = int(get_jwt_identity())

    data = request.get_json(silent=True) or {}

    other_user = data.get("other_user")

    if not other_user:
        return error_response("Other user is required")

    try:
        other_user = int(other_user)
    except (TypeError, ValueError):
        return error_response("Invalid other user")

    # ------------------------------------------------------
    # Mark every existing message as deleted for BOTH users
    # ------------------------------------------------------

    messages = ChatMessage.query.filter(
        (
            (ChatMessage.sender_id == user_id) &
            (ChatMessage.receiver_id == other_user)
        )
        |
        (
            (ChatMessage.sender_id == other_user) &
            (ChatMessage.receiver_id == user_id)
        )
    ).all()

    for message in messages:
        message.deleted_for_sender = True
        message.deleted_for_receiver = True

    # ------------------------------------------------------
    # Remove any previous clear markers for this pair
    # ------------------------------------------------------

    ChatClear.query.filter(
        (
            (ChatClear.user_id == user_id) &
            (ChatClear.other_user_id == other_user)
        )
        |
        (
            (ChatClear.user_id == other_user) &
            (ChatClear.other_user_id == user_id)
        )
    ).delete(synchronize_session=False)

    # ------------------------------------------------------
    # Create BOTH clear markers
    # ------------------------------------------------------

    db.session.add(
        ChatClear(
            user_id=user_id,
            other_user_id=other_user
        )
    )

    db.session.add(
        ChatClear(
            user_id=other_user,
            other_user_id=user_id
        )
    )

    db.session.commit()

    # ------------------------------------------------------
    # Tell BOTH clients immediately
    # ------------------------------------------------------

    payload = {
        "user_id": user_id,
        "other_user": other_user
    }

    mqtt_service.publish(
        mqtt_service.user_topic(other_user),
        {
            "type": "chat_cleared_everyone",
            **payload
        }
    )

    mqtt_service.publish(
        mqtt_service.user_topic(user_id),
        {
            "type": "chat_cleared_everyone",
            **payload
        }
    )

    return success_response(
        "Chat deleted for everyone"
    )
@api_bp.get("/chat/unread")
@jwt_required()
def unread_counts():

    user_id = int(get_jwt_identity())

    unread = db.session.query(
        ChatMessage.sender_id,
        db.func.count(ChatMessage.id)
    ).filter(
        ChatMessage.receiver_id == user_id,
        ChatMessage.is_read == False,
        ChatMessage.deleted_for_receiver == False
    ).group_by(
        ChatMessage.sender_id
    ).all()

    counts = {}
    total = 0

    for sender_id, count in unread:

        counts[str(sender_id)] = count
        total += count

    return success_response(
        "Unread counts retrieved",
        {
            "total": total,
            "users": counts
        }
    )
@api_bp.post("/notifications/fcm-token")
@jwt_required()
def register_fcm_token():

    user_id = int(get_jwt_identity())

    data = request.get_json(silent=True) or {}

    token = data.get("token")

    if not token:
        return error_response(
            "FCM token is required"
        )

    token = token.strip()

    existing = UserDeviceToken.query.filter_by(
        token=token
    ).first()

    if existing:

        existing.user_id = user_id
        existing.updated_at = datetime.utcnow()

    else:

        db.session.add(
            UserDeviceToken(
                user_id=user_id,
                token=token
            )
        )

    db.session.commit()

    return success_response(
        "FCM token registered"
    )
@api_bp.post("/calls/<string:call_id>/accept")
@jwt_required()
def accept_call_http(call_id):

    user_id = int(get_jwt_identity())

    call = mqtt_service._get_active_call(
        user_a=user_id,
        user_b=(
            mqtt_service.calls.get(str(call_id), {})
            .get("caller_id")
        ),
        call_id=call_id,
    )

    if not call:
        return error_response(
            "Call not found or no longer active",
            404
        )

    if int(call["receiver_id"]) != user_id:
        return error_response(
            "Only the receiver can accept this call",
            403
        )

    success = mqtt_service.handle_call_accept(
        mqtt_service.inbound_topic(user_id),
        {
            "type": "call_accept",
            "caller_id": call["caller_id"],
            "receiver_id": user_id,
            "call_id": call_id,
        }
    )

    if not success:
        return error_response(
            "Unable to accept call",
            409
        )

    return success_response(
        "Call accepted",
        {
            "call_id": call_id,
            "status": "accepted",
        }
    )


@api_bp.post("/calls/<string:call_id>/reject")
@jwt_required()
def reject_call_http(call_id):

    user_id = int(get_jwt_identity())

    call = mqtt_service.calls.get(str(call_id))

    if not call:
        return error_response(
            "Call not found or no longer active",
            404
        )

    if int(call["receiver_id"]) != user_id:
        return error_response(
            "Only the receiver can reject this call",
            403
        )

    success = mqtt_service.handle_call_reject(
        mqtt_service.inbound_topic(user_id),
        {
            "type": "call_reject",
            "caller_id": call["caller_id"],
            "receiver_id": user_id,
            "call_id": call_id,
        }
    )

    if not success:
        return error_response(
            "Unable to reject call",
            409
        )

    return success_response(
        "Call rejected",
        {
            "call_id": call_id,
            "status": "declined",
        }
    )
# ==========================================================
# GIFTS
# ==========================================================
@api_bp.get("/gifts")
@jwt_required()
def get_gifts():

    gifts = Gift.query.all()

    def clean_name(name):
        parts = name.split(" ")
        if parts and parts[0].isdigit():
            return " ".join(parts[1:])
        return name

    return success_response(
        "Gifts retrieved successfully",
        {
            "gifts": [
                {
                    "id": gift.id,
                    "name": clean_name(gift.name),
                    "price": gift.price,
                    "value": gift.value
                }
                for gift in gifts
            ]
        }
    )


@api_bp.post("/gifts/buy")
@jwt_required()
def buy_gift():

    data = request.get_json(silent=True)

    if not data:
        return error_response("Invalid request")

    user_id = int(get_jwt_identity())

    gift_id = data.get("gift_id")
    quantity = int(data.get("quantity", 1))

    if not gift_id:
        return error_response("Gift ID is required")

    gift = Gift.query.get(gift_id)

    if not gift:
        return error_response(
            "Gift not found",
            404
        )

    wallet = Wallet.query.filter_by(
        user_id=user_id
    ).first()

    if not wallet:

        wallet = Wallet(
            user_id=user_id,
            balance=0
        )

        db.session.add(wallet)
        db.session.commit()

    total_cost = gift.price * quantity

    if wallet.balance < total_cost:

        return error_response(
            "Insufficient balance"
        )

    wallet.balance -= total_cost

    gift_balance = UserGiftBalance.query.filter_by(
        user_id=user_id,
        gift_id=gift_id
    ).first()

    if not gift_balance:

        gift_balance = UserGiftBalance(
            user_id=user_id,
            gift_id=gift_id,
            quantity=0
        )

        db.session.add(gift_balance)

    gift_balance.quantity += quantity

    transaction = GiftTransaction(
        sender_id=user_id,
        receiver_id=user_id,
        post_id=None,
        gift_id=gift_id,
        quantity=quantity,
        total_amount=total_cost
    )

    db.session.add(transaction)
    db.session.commit()

    return success_response(
        "Gift added to inventory",
        {
            "gift_id": gift.id,
            "gift_name": gift.name,
            "quantity": gift_balance.quantity,
            "wallet_balance": wallet.balance
        }
    )


@api_bp.get("/gifts/count/<int:post_id>")
@jwt_required()

def gift_count(post_id):

    total = db.session.query(
        db.func.sum(
            GiftTransaction.quantity
        )
    ).filter_by(
        post_id=post_id
    ).scalar()

    return success_response(
        "Gift count retrieved",
        {
            "count": total or 0
        }
    )
@api_bp.post("/gifts/send")
@jwt_required()
def send_gift():

    try:
        data = request.get_json(silent=True)

        if not data:
            return error_response("Invalid request")

        user_id = int(get_jwt_identity())

        post_id = data.get("post_id")
        gift_id = data.get("gift_id")

        try:
            quantity = int(data.get("quantity", 1))
        except (TypeError, ValueError):
            return error_response("Invalid quantity")

        if not post_id:
            return error_response("Post ID is required")

        if not gift_id:
            return error_response("Gift ID is required")

        if quantity <= 0:
            return error_response("Invalid quantity")

        # --------------------------------------------------
        # GET POST AND GIFT
        # --------------------------------------------------

        gift = Gift.query.get(int(gift_id))
        post = Post.query.get(int(post_id))

        if not gift or not post:
            return error_response(
                "Invalid gift or post"
            )

        # --------------------------------------------------
        # LOCK USER GIFT BALANCE
        # --------------------------------------------------

        gift_balance = (
            UserGiftBalance.query
            .filter_by(
                user_id=user_id,
                gift_id=int(gift_id)
            )
            .with_for_update()
            .first()
        )

        if not gift_balance:
            return error_response(
                "You don't own this gift"
            )

        if gift_balance.quantity < quantity:
            return error_response(
                f"Only {gift_balance.quantity} left"
            )

        # --------------------------------------------------
        # CALCULATE REMAINING BEFORE MODIFYING/DELETING
        # --------------------------------------------------

        remaining = gift_balance.quantity - quantity

        # --------------------------------------------------
        # DEDUCT GIFT
        # --------------------------------------------------

        if remaining <= 0:
            remaining = 0
            db.session.delete(gift_balance)
        else:
            gift_balance.quantity = remaining

        # --------------------------------------------------
        # CREATOR PAYOUT
        # --------------------------------------------------

        creator_earn = 0.0

        if hasattr(gift, "payout") and gift.payout is not None:
            creator_earn = float(gift.payout) * quantity

        # --------------------------------------------------
        # SENDER
        # --------------------------------------------------

        sender = User.query.get(user_id)

        if not sender:
            db.session.rollback()

            return error_response(
                "Sender account not found"
            )

        # --------------------------------------------------
        # EARNING
        # --------------------------------------------------

        earning = Earning(
            user_id=post.user_id,
            amount=creator_earn
        )

        db.session.add(earning)

        # --------------------------------------------------
        # WALLET
        # --------------------------------------------------

        if creator_earn > 0:
            add_to_wallet(
                post.user_id,
                creator_earn
            )

        # --------------------------------------------------
        # NOTIFICATION
        # --------------------------------------------------

        notification = Notification(
            user_id=post.user_id,
            title="Gift Received",
            message=(
                f"{sender.full_name} sent you "
                f"{quantity} {gift.name}"
            )
        )

        db.session.add(notification)

        # --------------------------------------------------
        # TRANSACTION
        # --------------------------------------------------

        transaction = GiftTransaction(
            sender_id=user_id,
            receiver_id=post.user_id,
            post_id=int(post_id),
            gift_id=int(gift_id),
            quantity=quantity,
            total_amount=0
        )

        db.session.add(transaction)

        # --------------------------------------------------
        # COMMIT
        # --------------------------------------------------

        db.session.commit()

        # --------------------------------------------------
        # SUCCESS
        # --------------------------------------------------

        return success_response(
            "Gift sent successfully",
            {
                "remaining": remaining
            }
        )

    except Exception as e:

        db.session.rollback()

        print(
            "SEND GIFT API ERROR:",
            repr(e)
        )

        return error_response(
            f"Failed to send gift: {str(e)}"
        )
@api_bp.get("/gifts/my")
@jwt_required()
def my_gifts():

    user_id = int(get_jwt_identity())

    balances = db.session.query(
        Gift.id,
        Gift.name,
        UserGiftBalance.quantity
    ).join(
        UserGiftBalance,
        Gift.id == UserGiftBalance.gift_id
    ).filter(
        UserGiftBalance.user_id == user_id,
        UserGiftBalance.quantity > 0
    ).all()

    return success_response(
        "Gift inventory retrieved",
        {
            "gifts": [
                {
                    "id": gift_id,
                    "name": name,
                    "quantity": quantity
                }
                for gift_id, name, quantity in balances
            ]
        }
    )
@api_bp.post("/gifts/check-access")
@jwt_required()
def check_gift_access():

    data = request.get_json(silent=True)

    if not data:
        return error_response("Invalid request")

    user_id = int(get_jwt_identity())

    gift_id = data.get("gift_id")

    if not gift_id:
        return error_response("Gift ID is required")

    gift = Gift.query.get(gift_id)

    if not gift:
        return success_response(
            "Gift access checked",
            {
                "allowed": False
            }
        )

    wallet = Wallet.query.filter_by(
        user_id=user_id
    ).first()

    if not wallet:
        return success_response(
            "Gift access checked",
            {
                "allowed": False
            }
        )

    owned = GiftTransaction.query.filter_by(
        sender_id=user_id,
        gift_id=gift_id
    ).first()

    if not owned and wallet.balance < gift.price:
        return success_response(
            "Gift access checked",
            {
                "allowed": False
            }
        )

    return success_response(
        "Gift access checked",
        {
            "allowed": True
        }
    )
# ==========================================================
# SETTINGS
# ==========================================================
@api_bp.get("/settings/terms")
def terms():

    return success_response(
        "Terms retrieved successfully",
        {}
    )
@api_bp.get("/settings/about")
def about():

    return success_response(
        "About retrieved successfully",
        {}
    )
# ==========================================================
# NOTIFICATIONS
# ==========================================================

@api_bp.get("/notifications/count")
@jwt_required()
def notification_count():

    user_id = int(get_jwt_identity())

    count = Notification.query.filter_by(
        user_id=user_id,
        is_read=False
    ).count()

    return success_response(
        "Notification count retrieved",
        {
            "count": count
        }
    )
@api_bp.get("/notifications")
@jwt_required()
def notifications():

    user_id = int(get_jwt_identity())

    Notification.query.filter_by(
        user_id=user_id,
        is_read=False
    ).update(
        {
            "is_read": True
        }
    )

    db.session.commit()

    notifications = Notification.query.filter_by(
        user_id=user_id
    ).order_by(
        Notification.created_at.desc()
    ).all()

    return success_response(
        "Notifications retrieved",
        {
            "notifications": [
                {
                    "id": notification.id,
                    "title": notification.title,
                    "message": notification.message,
                    "is_read": notification.is_read,
                    "created_at": notification.created_at.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                }
                for notification in notifications
            ]
        }
    )
# ==========================================================
# SEARCH
# ==========================================================
@api_bp.get("/search")
@jwt_required()
def search():

    q = request.args.get(
        "q",
        ""
    ).strip()

    if not q:

        return success_response(
            "Search completed",
            {
                "users": [],
                "posts": [],
                "messages": [],
                "transactions": []
            }
        )

    user_id = int(get_jwt_identity())

    users = User.query.filter(
        User.full_name.ilike(f"%{q}%")
    ).limit(10).all()

    posts = Post.query.filter(
        Post.content.ilike(f"%{q}%")
    ).limit(10).all()

    messages = ChatMessage.query.filter(
        (
            (ChatMessage.sender_id == user_id) |
            (ChatMessage.receiver_id == user_id)
        ) &
        ChatMessage.message.ilike(f"%{q}%")
    ).limit(10).all()

    transactions = DepositTransaction.query.filter(
        DepositTransaction.paypal_order_id.ilike(f"%{q}%")
    ).limit(10).all()

    return success_response(
        "Search completed",
        {
            "users": [
                {
                    "id": user.id,
                    "name": user.full_name,
                    "dp": user.user_dp_pic
                }
                for user in users
            ],

            "posts": [
                {
                    "id": post.id,
                    "content": (
                        post.content[:100]
                        if post.content
                        else ""
                    )
                }
                for post in posts
            ],

            "messages": [
                {
                    "id": message.id,
                    "message": (
                        message.message[:100]
                        if message.message
                        else ""
                    ),
                    "sender": message.sender_id,
                    "receiver": message.receiver_id
                }
                for message in messages
            ],

            "transactions": [
                {
                    "id": transaction.id,
                    "reference": transaction.paypal_order_id,
                    "amount": transaction.amount
                }
                for transaction in transactions
            ]
        }
    )

# ==========================================================
# VIDEOS
# ==========================================================

@api_bp.post("/videos")
@jwt_required()
def videos():

    user_id = int(get_jwt_identity())

    data = request.get_json(silent=True) or {}

    page = int(data.get("page", 1))
    per_page = int(data.get("per_page", 10))

    if page < 1:
        page = 1

    if per_page < 1:
        per_page = 10

    if per_page > 50:
        per_page = 50

    videos_query = Post.query.filter_by(
        media_type="video"
    ).order_by(
        Post.created_at.desc()
    )

    pagination = videos_query.paginate(
        page=page,
        per_page=per_page,
        error_out=False
    )

    videos_result = []

    for video in pagination.items:

        user = User.query.get(video.user_id)

        total_likes = Like.query.filter_by(
            post_id=video.id,
            is_active=True
        ).count()

        total_comments = Comment.query.filter_by(
            post_id=video.id
        ).count()

        total_gifts = db.session.query(
            db.func.sum(
                GiftTransaction.quantity
            )
        ).filter_by(
            post_id=video.id
        ).scalar() or 0

        videos_result.append({

            "id": video.id,

            "user": {
                "id": video.user_id,

                "name": (
                    user.full_name
                    if user
                    else "Unknown"
                ),

                "dp": (
                    user.user_dp_pic
                    if user and user.user_dp_pic
                    else "default_avatar.png"
                )
            },

            "content": video.content or "",

            "media": video.media_url,

            "media_url": video.media_url,

            "likes": total_likes,

            "comments": total_comments,

            "gifts": total_gifts,

            "views": getattr(
                video,
                "views",
                0
            ),

            "created_at": (
                video.created_at.strftime(
                    "%Y-%m-%d %H:%M"
                )
                if video.created_at
                else None
            )
        })

    return success_response(
        "Videos retrieved",
        {
            "videos": videos_result,

            "total": pagination.total,

            "pages": pagination.pages,

            "current_page": pagination.page
        }
    )
# ==========================================================
# VIDEO VIEW
# ==========================================================

@api_bp.post("/videos/<int:post_id>/view")
@jwt_required()
def add_video_view(post_id):

    user_id = int(
        get_jwt_identity()
    )

    video = Post.query.filter_by(
        id=post_id,
        media_type="video"
    ).first()

    if not video:

        return error_response(
            "Video not found",
            404
        )

    # ------------------------------------------------------
    # If Post already has a views column
    # ------------------------------------------------------

    if hasattr(video, "views"):

        video.views = (
            video.views or 0
        ) + 1

        db.session.commit()

        return success_response(
            "Video view recorded",
            {
                "video_id": video.id,
                "views": video.views
            }
        )

    return error_response(
        "Video view tracking is not configured",
        500
    )
# ==========================================================
# ADMIN
# ==========================================================
def admin_only():

    user = User.query.get(
        int(get_jwt_identity())
    )

    if not user:
        return None, error_response(
            "User not found",
            404
        )

    if not user.is_admin:
        return None, error_response(
            "Admin access only",
            403
        )

    return user, None
@api_bp.get("/admin/dashboard")
@jwt_required()
def admin_dashboard():

    _, error = admin_only()

    if error:
        return error

    revenue = db.session.query(
        db.func.sum(
            GiftTransaction.total_amount
        )
    ).scalar() or 0

    payouts = db.session.query(
        db.func.sum(
            Earning.amount
        )
    ).scalar() or 0

    profit = revenue - payouts

    total_users = User.query.count()

    total_posts = Post.query.count()

    total_comments = Comment.query.count()

    total_likes = Like.query.count()

    total_gifts = db.session.query(
        db.func.sum(
            GiftTransaction.quantity
        )
    ).scalar() or 0

    popular_gifts = db.session.query(
        Gift.name,
        db.func.sum(
            GiftTransaction.quantity
        )
    ).join(
        GiftTransaction,
        Gift.id == GiftTransaction.gift_id
    ).group_by(
        Gift.name
    ).order_by(
        db.func.sum(
            GiftTransaction.quantity
        ).desc()
    ).limit(10).all()

    top_creators = db.session.query(
        User.full_name,
        db.func.sum(
            Earning.amount
        )
    ).join(
        Earning,
        User.id == Earning.user_id
    ).group_by(
        User.full_name
    ).order_by(
        db.func.sum(
            Earning.amount
        ).desc()
    ).limit(10).all()

    recent_users = User.query.order_by(
        User.timestamp.desc()
    ).limit(10).all()

    recent_posts = Post.query.order_by(
        Post.created_at.desc()
    ).limit(10).all()

    return success_response(
        "Dashboard retrieved",
        {
            "revenue": revenue,
            "payouts": payouts,
            "profit": profit,
            "total_users": total_users,
            "total_posts": total_posts,
            "total_comments": total_comments,
            "total_likes": total_likes,
            "total_gifts": total_gifts,
            "popular_gifts": [
                {
                    "name": name,
                    "quantity": quantity
                }
                for name, quantity in popular_gifts
            ],
            "top_creators": [
                {
                    "name": name,
                    "earnings": earnings
                }
                for name, earnings in top_creators
            ],
            "recent_users": [
                {
                    "id": user.id,
                    "full_name": user.full_name,
                    "phone": user.phone,
                    "email": user.email,
                    "created_at": user.timestamp.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                }
                for user in recent_users
            ],
            "recent_posts": [
                {
                    "id": post.id,
                    "user_id": post.user_id,
                    "content": post.content,
                    "media_url": post.media_url,
                    "media_type": post.media_type,
                    "created_at": post.created_at.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                }
                for post in recent_posts
            ]
        }
    )
@api_bp.get("/admin/users")
@jwt_required()
def admin_users():

    _, error = admin_only()

    if error:
        return error

    users = User.query.order_by(
        User.timestamp.desc()
    ).all()

    return success_response(
        "Users retrieved",
        {
            "users": [
                {
                    "id": user.id,
                    "full_name": user.full_name,
                    "phone": user.phone,
                    "email": user.email,
                    "country": user.country,
                    "is_verified": user.is_verified,
                    "is_admin": user.is_admin,
                    "balance": user.balance,
                    "created_at": user.timestamp.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                }
                for user in users
            ]
        }
    )
@api_bp.delete("/admin/users")
@jwt_required()
def delete_selected_users():

    _, error = admin_only()

    if error:
        return error

    data = request.get_json(silent=True)

    if not data:
        return error_response("Invalid request")

    user_ids = data.get("user_ids", [])

    if not user_ids:
        return error_response("No users selected")

    for uid in user_ids:

        user = User.query.get(uid)

        if not user:
            continue

        if user.is_admin:
            continue

        Notification.query.filter_by(
            user_id=user.id
        ).delete()

        Post.query.filter_by(
            user_id=user.id
        ).delete()

        Comment.query.filter_by(
            user_id=user.id
        ).delete()

        Like.query.filter_by(
            user_id=user.id
        ).delete()

        Buddy.query.filter(
            (Buddy.user_id == user.id) |
            (Buddy.buddy_id == user.id)
        ).delete()

        Wallet.query.filter_by(
            user_id=user.id
        ).delete()

        Earning.query.filter_by(
            user_id=user.id
        ).delete()

        UserGiftBalance.query.filter_by(
            user_id=user.id
        ).delete()

        ChatMessage.query.filter(
            (ChatMessage.sender_id == user.id) |
            (ChatMessage.receiver_id == user.id)
        ).delete()

        WithdrawalRequest.query.filter_by(
            user_id=user.id
        ).delete()

        DepositTransaction.query.filter_by(
            user_id=user.id
        ).delete()

        db.session.delete(user)

    db.session.commit()

    return success_response(
        "Selected users deleted successfully"
    )


@api_bp.delete("/admin/posts/<int:post_id>")
@jwt_required()
def delete_post_admin(post_id):

    _, error = admin_only()

    if error:
        return error

    post = Post.query.get(post_id)

    if not post:
        return error_response(
            "Post not found",
            404
        )

    if post.media_url:

        try:

            filename = os.path.basename(
                post.media_url
            )

            path = os.path.join(
                app.config["POST_UPLOAD_FOLDER"],
                filename
            )

            if os.path.exists(path):
                os.remove(path)

        except Exception as e:
            print("Media delete error:", e)

    Like.query.filter_by(
        post_id=post.id
    ).delete()

    Comment.query.filter_by(
        post_id=post.id
    ).delete()

    GiftTransaction.query.filter_by(
        post_id=post.id
    ).delete()

    db.session.delete(post)

    db.session.commit()

    return success_response(
        "Post deleted successfully"
    )


@api_bp.get("/admin/posts")
@jwt_required()
def admin_posts():

    _, error = admin_only()

    if error:
        return error

    posts = Post.query.order_by(
        Post.created_at.desc()
    ).all()

    result = []

    for post in posts:

        user = User.query.get(
            post.user_id
        )

        likes = Like.query.filter_by(
            post_id=post.id,
            is_active=True
        ).count()

        comments = Comment.query.filter_by(
            post_id=post.id
        ).count()

        gifts = db.session.query(
            db.func.sum(
                GiftTransaction.quantity
            )
        ).filter_by(
            post_id=post.id
        ).scalar() or 0

        result.append(
            {
                "id": post.id,
                "user_name": (
                    user.full_name
                    if user else "Unknown"
                ),
                "content": post.content,
                "media": post.media_url,
                "type": post.media_type,
                "created_at": post.created_at.strftime(
                    "%Y-%m-%d %H:%M"
                ),
                "likes": likes,
                "comments": comments,
                "gifts": gifts
            }
        )

    return success_response(
        "Posts retrieved",
        {
            "posts": result
        }
    )
@api_bp.delete("/admin/posts")
@jwt_required()
def delete_selected_posts():

    _, error = admin_only()

    if error:
        return error

    data = request.get_json(silent=True)

    if not data:
        return error_response("Invalid request")

    post_ids = data.get("post_ids", [])

    if not post_ids:
        return error_response("No posts selected")

    for pid in post_ids:

        post = Post.query.get(pid)

        if not post:
            continue

        if post.media_url:

            try:

                filename = os.path.basename(
                    post.media_url
                )

                path = os.path.join(
                    app.config["POST_UPLOAD_FOLDER"],
                    filename
                )

                if os.path.exists(path):
                    os.remove(path)

            except Exception as e:
                print("Delete error:", e)

        Like.query.filter_by(
            post_id=post.id
        ).delete()

        Comment.query.filter_by(
            post_id=post.id
        ).delete()

        GiftTransaction.query.filter_by(
            post_id=post.id
        ).delete()

        db.session.delete(post)

    db.session.commit()

    return success_response(
        "Selected posts deleted successfully"
    )


@api_bp.delete("/admin/posts/all")
@jwt_required()
def clear_all_posts():

    _, error = admin_only()

    if error:
        return error

    posts = Post.query.all()

    for post in posts:

        if post.media_url:

            try:

                filename = os.path.basename(
                    post.media_url
                )

                path = os.path.join(
                    app.config["POST_UPLOAD_FOLDER"],
                    filename
                )

                if os.path.exists(path):
                    os.remove(path)

            except Exception as e:
                print("Delete error:", e)

        Like.query.filter_by(
            post_id=post.id
        ).delete()

        Comment.query.filter_by(
            post_id=post.id
        ).delete()

        GiftTransaction.query.filter_by(
            post_id=post.id
        ).delete()

        db.session.delete(post)

    db.session.commit()

    return success_response(
        "All posts cleared successfully"
    )


@api_bp.get("/admin/withdrawals")
@jwt_required()
def admin_withdrawals():

    _, error = admin_only()

    if error:
        return error

    requests = WithdrawalRequest.query.order_by(
        WithdrawalRequest.created_at.desc()
    ).all()

    return success_response(
        "Withdrawal requests retrieved",
        {
            "requests": [
                {
                    "id": req.id,
                    "user_id": req.user_id,
                    "amount": req.amount,
                    "account_name": req.account_name,
                    "bank_name": req.bank_name,
                    "account_number": req.account_number,
                    "status": req.status,
                    "created_at": req.created_at.strftime(
                        "%Y-%m-%d %H:%M"
                    ),
                    "processed_at": (
                        req.processed_at.strftime(
                            "%Y-%m-%d %H:%M"
                        )
                        if req.processed_at
                        else None
                    )
                }
                for req in requests
            ]
        }
    )
@api_bp.post("/admin/withdrawals/<int:id>/approve")
@jwt_required()
def approve_withdrawal(id):

    _, error = admin_only()

    if error:
        return error

    req = WithdrawalRequest.query.get(id)

    if not req:
        return error_response(
            "Withdrawal request not found",
            404
        )

    if req.status != "pending":
        return error_response(
            "Withdrawal request has already been processed"
        )

    wallet = Wallet.query.filter_by(
        user_id=req.user_id
    ).first()

    if not wallet:
        return error_response(
            "Wallet not found",
            404
        )

    if wallet.balance < req.amount:

        req.status = "rejected"

        req.processed_at = datetime.utcnow()

        db.session.commit()

        return error_response(
            "Insufficient wallet balance. Withdrawal rejected."
        )

    wallet.balance -= req.amount

    req.status = "approved"

    req.processed_at = datetime.utcnow()

    db.session.commit()

    return success_response(
        "Withdrawal approved successfully"
    )


@api_bp.post("/admin/withdrawals/<int:id>/reject")
@jwt_required()
def reject_withdrawal(id):

    _, error = admin_only()

    if error:
        return error

    req = WithdrawalRequest.query.get(id)

    if not req:
        return error_response(
            "Withdrawal request not found",
            404
        )

    if req.status != "pending":
        return error_response(
            "Withdrawal request has already been processed"
        )

    req.status = "rejected"

    req.processed_at = datetime.utcnow()

    db.session.commit()

    return success_response(
        "Withdrawal rejected successfully"
    )

# ==========================================================
# START APPLICATION
# ==========================================================

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=port,
        debug=False
    )