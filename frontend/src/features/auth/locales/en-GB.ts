// Passkey (WebAuthn) sign-in and settings strings; overlays the shared locale bundle.
export default {
  translation: {
    "auth.passkey_failed": "The passkey was not accepted. Try again or use a code.",
    "auth.passkey_use": "Use a passkey",
    "settings.passkeys_title": "Passkeys",
    "settings.passkeys_hint": "Use your device (fingerprint, face, PIN) or a security key instead of typing a code.",
    "settings.passkey_remove": "Remove",
    "settings.passkey_name": "Name (e.g. work laptop)",
    "settings.passkey_add": "Add a passkey",
    "settings.passkeys_unsupported": "This browser does not support passkeys.",
    "settings.step_up_hint": "Confirm with your password and a second factor: a code from your authenticator app, a recovery code or a passkey.",
    "settings.step_up_password_hint": "Enter your password to continue.",
    "settings.step_up_no_recovery": "A recovery code is not accepted for this step.",
    "settings.passkey_create": "Create the passkey",
    "api_errors.auth.step_up_failed": "Not confirmed. Check your password and the code, or try your passkey again.",
    "auth.custom_logo_alt": "Custom logo",
    "auth.preview_badge": "Preview · {{path}}",
  },
};
