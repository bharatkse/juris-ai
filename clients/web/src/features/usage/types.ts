import type { components } from "@/types/openapi";

type Schemas = components["schemas"];

export type QuotaWindow = Schemas["UsageWarning"]["quota_window"];
export type UsageWarning = Schemas["UsageWarning"];
export type QuotaMeter = Schemas["QuotaMeterResponse"];
export type MyTokenUsage = Schemas["MyTokenUsageResponse"];
export type QueryTokenUsage = Schemas["QueryTokenUsageResponse"];
export type UserTokenTotal = Schemas["UserTokenTotalResponse"];
export type UserTokenTotalList = Schemas["UserTokenTotalListResponse"];
export type QuotaSettings = Schemas["QuotaSettingsResponse"];
export type UpdateQuotaSettings = Schemas["UpdateQuotaSettingsRequest"];
export type RoleQuotaLimit = Schemas["RoleQuotaLimitBody"];
export type UserQuotaOverride = Schemas["UserQuotaOverrideBody"];
