import type { AccountRole, SocialPlatform } from "@contracts/types";

// Accounts offered on the landing page. The ids come from contracts/fixtures/users.json, which the api seeds.
export const ACCOUNTS: { userId: string; role: AccountRole; name: string; detail: string; platform?: SocialPlatform }[] = [
  { userId: "usr_brand_volt", role: "BRAND", name: "VOLT Energy", detail: "Demo brand" },
  { userId: "usr_inf_andrei", role: "INFLUENCER", name: "Andrei", detail: "@andrei.vibes", platform: "TIKTOK" },
  { userId: "usr_inf_ioana", role: "INFLUENCER", name: "Ioana", detail: "@ioana.on.tour", platform: "INSTAGRAM" },
  { userId: "usr_inf_maria", role: "INFLUENCER", name: "Maria", detail: "@maria.eats", platform: "TIKTOK" },
  { userId: "usr_inf_radu", role: "INFLUENCER", name: "Radu", detail: "@radu.lens", platform: "INSTAGRAM" },
];

// The HypeUp team demo account (api: team_users table, role ADMIN). Opens the Platform page.
export const TEAM_ACCOUNT = "usr_team_hypeup";
