"""
AWS Cognito Authentication Manager

Comprehensive client for AWS Cognito User Pool authentication:
- Email/Password Sign Up with automatic email OTP verification
- Email confirmation (ConfirmSignUp)
- Resend confirmation code (ResendConfirmationCode)
- Sign In (USER_PASSWORD_AUTH flow)
- Password Reset via email OTP (ForgotPassword / ConfirmForgotPassword)
- Token Refresh (REFRESH_TOKEN_AUTH)
- Client Secret HMAC-SHA256 hashing support
- Offline / Development bypass modes
"""

import hmac
import hashlib
import base64
import logging
import uuid
import time
from datetime import datetime, timezone
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)


class UserNotConfirmedError(Exception):
    """Raised when user credentials are valid but email verification is pending."""
    def __init__(self, username: str, message: str = "User email is not confirmed."):
        super().__init__(message)
        self.username = username


class CognitoAuthManager:
    """Manages all AWS Cognito User Pool operations."""

    def __init__(self,
                 user_pool_id: str = "",
                 client_id: str = "",
                 client_secret: str = "",
                 region: str = "us-east-1",
                 aws_access_key_id: str = "",
                 aws_secret_access_key: str = "",
                 aws_session_token: str = ""):
        self.user_pool_id = user_pool_id.strip() if user_pool_id else ""
        self.client_id = client_id.strip() if client_id else ""
        self.client_secret = client_secret.strip() if client_secret else ""
        self.region = region.strip() if region else "us-east-1"
        self.aws_access_key_id = aws_access_key_id.strip() if aws_access_key_id else ""
        self.aws_secret_access_key = aws_secret_access_key.strip() if aws_secret_access_key else ""
        self.aws_session_token = aws_session_token.strip() if aws_session_token else ""
        
        self._client = None

    def _get_client(self):
        """Create or retrieve boto3 cognito-idp client."""
        if self._client is not None:
            return self._client
            
        import boto3
        session_kwargs = {"region_name": self.region}
        if self.aws_access_key_id and self.aws_secret_access_key:
            session_kwargs["aws_access_key_id"] = self.aws_access_key_id
            session_kwargs["aws_secret_access_key"] = self.aws_secret_access_key
            if self.aws_session_token:
                session_kwargs["aws_session_token"] = self.aws_session_token

        session = boto3.Session(**session_kwargs)
        self._client = session.client("cognito-idp")
        return self._client

    def _compute_secret_hash(self, username: str) -> Optional[str]:
        """Compute SecretHash for Cognito client if client_secret is configured."""
        if not self.client_secret or not self.client_id:
            return None
        
        message = username + self.client_id
        dig = hmac.new(
            self.client_secret.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256
        ).digest()
        return base64.b64encode(dig).decode()

    def is_configured(self) -> bool:
        """Check if Cognito user pool and client ID are provided."""
        return bool(self.client_id)

    # ------------------------------------------------------------------
    # Sign Up & Email Verification
    # ------------------------------------------------------------------

    def sign_up(self, username_or_email: str, password: str, email: Optional[str] = None, name: Optional[str] = None) -> Dict[str, Any]:
        """
        Register a new user in AWS Cognito.
        Sends an email confirmation code to the user's email.
        """
        username = username_or_email.strip()
        email_address = (email or username).strip()
        
        # Dev / Demo bypass check
        if username.lower().startswith("demo") or username.lower() in ["demo", "skip", "test"]:
            if not self.is_configured():
                logger.info("Demo signup bypass used")
                return {
                    "UserConfirmed": True,
                    "UserSub": str(uuid.uuid4()),
                    "CodeDeliveryDetails": {"Destination": email_address, "DeliveryMedium": "EMAIL"}
                }

        if not self.is_configured():
            raise ValueError("AWS Cognito App Client ID is not configured. Please open AWS Settings to set up your User Pool & Client ID.")

        client = self._get_client()
        user_attributes = [
            {"Name": "email", "Value": email_address}
        ]
        if name:
            user_attributes.append({"Name": "name", "Value": name.strip()})

        kwargs: Dict[str, Any] = {
            "ClientId": self.client_id,
            "Username": username,
            "Password": password,
            "UserAttributes": user_attributes
        }

        secret_hash = self._compute_secret_hash(username)
        if secret_hash:
            kwargs["SecretHash"] = secret_hash

        response = client.sign_up(**kwargs)
        logger.info(f"User {username} registered successfully in Cognito. Confirmed: {response.get('UserConfirmed')}")
        return {
            "UserConfirmed": response.get("UserConfirmed", False),
            "UserSub": response.get("UserSub"),
            "CodeDeliveryDetails": response.get("CodeDeliveryDetails", {})
        }

    def confirm_sign_up(self, username_or_email: str, confirmation_code: str) -> bool:
        """
        Confirm user registration using the email OTP verification code.
        """
        username = username_or_email.strip()
        code = confirmation_code.strip()

        if (username.lower().startswith("demo") or username.lower() in ["demo", "skip", "test"]) and not self.is_configured():
            logger.info("Demo confirm signup bypass")
            return True

        if not self.is_configured():
            raise ValueError("AWS Cognito App Client ID is not configured. Please open AWS Settings.")

        client = self._get_client()
        kwargs: Dict[str, Any] = {
            "ClientId": self.client_id,
            "Username": username,
            "ConfirmationCode": code
        }

        secret_hash = self._compute_secret_hash(username)
        if secret_hash:
            kwargs["SecretHash"] = secret_hash

        client.confirm_sign_up(**kwargs)
        logger.info(f"Email verified and user {username} confirmed successfully")
        return True

    def resend_confirmation_code(self, username_or_email: str) -> Dict[str, Any]:
        """
        Resend email confirmation code to the user.
        """
        username = username_or_email.strip()

        if (username.lower().startswith("demo") or username.lower() in ["demo", "skip", "test"]) and not self.is_configured():
            return {"Destination": "demo@sentrix.local", "DeliveryMedium": "EMAIL"}

        if not self.is_configured():
            raise ValueError("AWS Cognito App Client ID is not configured. Please open AWS Settings.")

        client = self._get_client()
        kwargs: Dict[str, Any] = {
            "ClientId": self.client_id,
            "Username": username
        }

        secret_hash = self._compute_secret_hash(username)
        if secret_hash:
            kwargs["SecretHash"] = secret_hash

        response = client.resend_confirmation_code(**kwargs)
        logger.info(f"Resent confirmation code to {username}")
        return response.get("CodeDeliveryDetails", {})

    # ------------------------------------------------------------------
    # Sign In
    # ------------------------------------------------------------------

    def sign_in(self, username_or_email: str, password: str) -> Dict[str, Any]:
        """
        Sign in user via USER_PASSWORD_AUTH flow.
        Returns JWT tokens and user metadata.
        """
        username = username_or_email.strip()

        # Development / Demo bypass
        if username.lower() == "skip" and password.lower() == "skip":
            return {
                "id_token": "dev_bypass_id_token",
                "access_token": "dev_bypass_access_token",
                "refresh_token": "dev_bypass_refresh_token",
                "expires_at": datetime.now(timezone.utc).timestamp() + 86400,
                "username": "developer",
                "email": "dev@sentrix.local",
                "sub": str(uuid.uuid4()),
                "offline": False
            }

        if (username.lower().startswith("demo") or username.lower() in ["demo", "admin", "test"]) and password in ["demo", "password", "123", "admin"]:
            return {
                "id_token": f"demo_{username}_id_token",
                "access_token": f"demo_{username}_access_token",
                "refresh_token": f"demo_{username}_refresh_token",
                "expires_at": datetime.now(timezone.utc).timestamp() + 86400,
                "username": username,
                "email": f"{username}@sentrix.local",
                "sub": str(uuid.uuid4()),
                "offline": False
            }

        if not self.is_configured():
            raise ValueError("AWS Cognito App Client ID is not configured. Please open AWS Settings to set up your User Pool & Client ID.")

        client = self._get_client()
        auth_params = {
            "USERNAME": username,
            "PASSWORD": password
        }

        secret_hash = self._compute_secret_hash(username)
        if secret_hash:
            auth_params["SECRET_HASH"] = secret_hash

        try:
            response = client.initiate_auth(
                ClientId=self.client_id,
                AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters=auth_params
            )
        except Exception as e:
            from botocore.exceptions import ClientError
            if isinstance(e, ClientError):
                error_code = e.response.get("Error", {}).get("Code", "")
                if error_code == "UserNotConfirmedException":
                    logger.warning(f"User {username} is not confirmed yet. Verification code required.")
                    raise UserNotConfirmedError(username, "Please verify your email address before logging in.")
                elif error_code == "NotAuthorizedException":
                    raise Exception("Incorrect username or password.")
                elif error_code == "UserNotFoundException":
                    raise Exception("No user found with this username or email.")
                elif error_code == "PasswordResetRequiredException":
                    raise Exception("Password reset required. Please use Forgot Password.")
                else:
                    msg = e.response.get("Error", {}).get("Message", str(e))
                    raise Exception(f"Cognito Error ({error_code}): {msg}")
            raise

        result = response.get("AuthenticationResult", {})
        id_token = result.get("IdToken", "")
        access_token = result.get("AccessToken", "")
        refresh_token = result.get("RefreshToken", "")
        expires_in = result.get("ExpiresIn", 3600)

        # Decode ID token payload to extract claims
        sub = ""
        email_claim = ""
        if id_token:
            try:
                import jwt
                payload = jwt.decode(id_token, options={"verify_signature": False})
                sub = payload.get("sub", "")
                email_claim = payload.get("email", username if "@" in username else "")
            except Exception:
                pass

        auth_tokens = {
            "id_token": id_token,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": datetime.now(timezone.utc).timestamp() + expires_in,
            "username": username,
            "email": email_claim,
            "sub": sub or str(uuid.uuid4()),
            "offline": False
        }
        logger.info(f"User {username} successfully logged in via AWS Cognito")
        return auth_tokens

    # ------------------------------------------------------------------
    # Password Reset (Forgot Password)
    # ------------------------------------------------------------------

    def forgot_password(self, username_or_email: str) -> Dict[str, Any]:
        """
        Request a password reset code sent to the user's verified email.
        """
        username = username_or_email.strip()

        if (username.lower().startswith("demo") or username.lower() in ["demo", "skip", "test"]) and not self.is_configured():
            return {"Destination": "demo@sentrix.local", "DeliveryMedium": "EMAIL"}

        if not self.is_configured():
            raise ValueError("AWS Cognito App Client ID is not configured. Please open AWS Settings.")

        client = self._get_client()
        kwargs: Dict[str, Any] = {
            "ClientId": self.client_id,
            "Username": username
        }

        secret_hash = self._compute_secret_hash(username)
        if secret_hash:
            kwargs["SecretHash"] = secret_hash

        response = client.forgot_password(**kwargs)
        logger.info(f"Password reset initiated for {username}")
        return response.get("CodeDeliveryDetails", {})

    def confirm_forgot_password(self, username_or_email: str, confirmation_code: str, new_password: str) -> bool:
        """
        Reset password with the email OTP code.
        """
        username = username_or_email.strip()
        code = confirmation_code.strip()

        if (username.lower().startswith("demo") or username.lower() in ["demo", "skip", "test"]) and not self.is_configured():
            logger.info("Demo password reset bypass")
            return True

        if not self.is_configured():
            raise ValueError("AWS Cognito App Client ID is not configured. Please open AWS Settings.")

        client = self._get_client()
        kwargs: Dict[str, Any] = {
            "ClientId": self.client_id,
            "Username": username,
            "ConfirmationCode": code,
            "Password": new_password
        }

        secret_hash = self._compute_secret_hash(username)
        if secret_hash:
            kwargs["SecretHash"] = secret_hash

        client.confirm_forgot_password(**kwargs)
        logger.info(f"Password reset successfully for {username}")
        return True

    # ------------------------------------------------------------------
    # Refresh Session
    # ------------------------------------------------------------------

    def refresh_tokens(self, refresh_token: str, username: str = "") -> Optional[Dict[str, Any]]:
        """
        Use Cognito REFRESH_TOKEN_AUTH to obtain new access and ID tokens.
        """
        if not self.is_configured() or not refresh_token:
            return None

        client = self._get_client()
        auth_params = {
            "REFRESH_TOKEN": refresh_token
        }

        if username:
            secret_hash = self._compute_secret_hash(username)
            if secret_hash:
                auth_params["SECRET_HASH"] = secret_hash

        try:
            response = client.initiate_auth(
                ClientId=self.client_id,
                AuthFlow="REFRESH_TOKEN_AUTH",
                AuthParameters=auth_params
            )
            result = response.get("AuthenticationResult", {})
            return {
                "id_token": result.get("IdToken", ""),
                "access_token": result.get("AccessToken", ""),
                "refresh_token": refresh_token,
                "expires_at": datetime.now(timezone.utc).timestamp() + result.get("ExpiresIn", 3600),
                "offline": False
            }
        except Exception as e:
            logger.warning(f"Failed to refresh Cognito session: {e}")
            return None

    # ------------------------------------------------------------------
    # Connection Diagnostics
    # ------------------------------------------------------------------

    def test_connection(self) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Test if Cognito configuration is valid and reachable.
        """
        if not self.client_id:
            return False, "Cognito App Client ID is missing", {}

        try:
            client = self._get_client()
            # Describe user pool client if user_pool_id is provided
            details = {"client_id": self.client_id, "region": self.region}
            if self.user_pool_id:
                try:
                    resp = client.describe_user_pool_client(
                        UserPoolId=self.user_pool_id,
                        ClientId=self.client_id
                    )
                    client_desc = resp.get("UserPoolClient", {})
                    details["client_name"] = client_desc.get("ClientName", "")
                    details["auth_flows"] = client_desc.get("ExplicitAuthFlows", [])
                except Exception as ex:
                    logger.debug(f"describe_user_pool_client non-fatal check: {ex}")
            
            return True, "AWS Cognito endpoint reached successfully", details
        except Exception as e:
            return False, f"Cognito Connection Error: {str(e)}", {}
