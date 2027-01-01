# Google Sign-In Setup Guide (FILM FEST 2027)

FILM FEST 2027 uses **Google Identity Services (GIS) ID-token verification**:
1. The browser displays **Continue with Google** via `https://accounts.google.com/gsi/client`.
2. Google returns a signed JWT **ID token** (`credential`) directly to the page.
3. The frontend sends **only** `{ "credential": "<id_token>" }` to `POST /api/auth/google/` (with CSRF protection).
4. Django verifies the signature, `iss`, `aud`, `exp`, `email_verified`, and allowed domain server-side using `google-auth`, links or creates the user account without elevating roles, and sets the standard `HttpOnly` Django session cookie.

> **No Google OAuth Client Secret is required** for this ID-token flow, and **no tokens are stored in `localStorage` or `sessionStorage`**.

---

## 1. Google Cloud Console Configuration

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select/create a project for **FILM FEST 2027**.
2. Go to **APIs & Services → OAuth consent screen** (or **Google Auth Platform → Branding / Audience**):
   - App name: `FILM FEST 2027 — Film Club REC`
   - User support email & developer contact email: your club organizer email.
   - Audience:
     - Choose **Internal** if you *only* ever want `@rajalakshmi.edu.in` Google Workspace users to sign in, **OR**
     - Choose **External** (and publish from *Testing* to *In production*) if cross-college or non-Workspace accounts may sign in later (domain enforcement still happens strictly on the Django backend via `GOOGLE_ALLOWED_DOMAINS`).
   - Scopes: only default `openid`, `email`, `profile` (no sensitive scopes needed).
3. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - Application type: **Web application**
   - Name: `FILM FEST 2027 Web`
   - **Authorized JavaScript origins** (exact origin, **no trailing slash**):
     - `http://localhost:5173`
     - `https://rec-film-fest-2027.onrender.com`
     - *(Add your final production custom domain if different.)*
   - **Authorized redirect URIs**: *Not required* for the GIS popup ID-token callback flow. (Leave blank unless you later add a redirect-based flow.)
4. Copy the generated **Client ID** (`*.apps.googleusercontent.com`).

---

## 2. Environment Variables Required

### Backend (local `.env` and Render API service `rec-film-fest-2027-api-sg`)
```env
GOOGLE_OAUTH_CLIENT_ID=<your-web-client-id>.apps.googleusercontent.com
# Comma-separated allowed email domains (defaults strictly to rajalakshmi.edu.in).
# Use * only if you intentionally want cross-college Google accounts enabled.
GOOGLE_ALLOWED_DOMAINS=rajalakshmi.edu.in
```

### Frontend (local `.env` and Render static site `rec-film-fest-2027`)
```env
VITE_GOOGLE_CLIENT_ID=<your-web-client-id>.apps.googleusercontent.com
```
> Both backend and frontend must use the **exact same** Web Client ID. Rebuild the frontend after setting `VITE_GOOGLE_CLIENT_ID` because Vite bakes `VITE_*` variables at build time.

---

## 3. Important Note on Existing Accounts & Cross-College Registration

- By default, `GOOGLE_ALLOWED_DOMAINS` is set to **`rajalakshmi.edu.in`**, enforcing college-only Google Sign-In as requested.
- **Note:** Some existing events in the database have `allow_cross_college=True`, and some existing organizer accounts (e.g., `@gmail.com`) use non-REC email domains. Those accounts can **continue using Email + Password / Email OTP login** unaffected, **or** you can expand `GOOGLE_ALLOWED_DOMAINS` if organizers explicitly approve allowing other domains via Google Sign-In.
- Existing roles, permissions, bookings, tickets, and payment history are always preserved when Google Sign-In links to an existing account by verified email.
