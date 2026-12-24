// Passkey (WebAuthn) sign-in and settings strings; overlays the shared locale bundle.
export default {
  translation: {
    "auth.passkey_failed": "未接受通行密钥。请重试或使用验证码。",
    "auth.passkey_use": "使用通行密钥",
    "settings.passkeys_title": "通行密钥",
    "settings.passkeys_hint": "无需输入验证码，使用设备（指纹、人脸、PIN）或安全密钥即可。",
    "settings.passkey_remove": "移除",
    "settings.passkey_name": "名称（例如：工作笔记本电脑）",
    "settings.passkey_add": "添加通行密钥",
    "settings.passkeys_unsupported": "此浏览器不支持通行密钥。",
    "settings.step_up_hint": "请使用密码和第二重验证进行确认：身份验证器应用中的验证码、恢复代码或通行密钥。",
    "settings.step_up_password_hint": "请输入密码以继续。",
    "settings.step_up_no_recovery": "此步骤不接受恢复代码。",
    "settings.passkey_create": "创建通行密钥",
    "api_errors.auth.step_up_failed": "未能确认。请检查密码和验证码，或重新尝试通行密钥。",
    "auth.custom_logo_alt": "自定义徽标",
    "auth.preview_badge": "预览 · {{path}}",
  },
};
