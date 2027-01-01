from django.urls import path
from .views import (
    CsrfTokenView,
    GoogleLoginView,
    LoginView,
    LogoutView,
    MeView,
    OTPSendView,
    OTPVerifyView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    PasswordResetView,
    SignupView,
)

urlpatterns = [
    path('csrf/', CsrfTokenView.as_view(), name='auth-csrf'),
    path('signup/', SignupView.as_view(), name='auth-signup'),
    path('otp/send/', OTPSendView.as_view(), name='auth-otp-send'),
    path('otp/verify/', OTPVerifyView.as_view(), name='auth-otp-verify'),
    path('password-reset/', PasswordResetView.as_view(), name='auth-password-reset'),
    path('password-reset/request/', PasswordResetRequestView.as_view(), name='auth-password-reset-request'),
    path('password-reset/confirm/', PasswordResetConfirmView.as_view(), name='auth-password-reset-confirm'),
    path('login/', LoginView.as_view(), name='auth-login'),
    path('google/', GoogleLoginView.as_view(), name='auth-google'),
    path('logout/', LogoutView.as_view(), name='auth-logout'),
    path('me/', MeView.as_view(), name='auth-me'),
]
