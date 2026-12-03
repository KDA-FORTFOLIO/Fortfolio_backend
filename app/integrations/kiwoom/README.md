# Kiwoom integration

Keep Kiwoom authentication and account API calls inside this integration module. The rest of the application should consume a normalized portfolio representation rather than Kiwoom-specific response fields.

Before implementing the adapter, confirm the bootcamp's in-app authentication flow, mock-account permissions, exact request/response fields, and token refresh rules. This scaffold intentionally does not guess Kiwoom environment-variable names or make account/API requests.
