import { redirect } from "next/navigation";

// "/account" 已被 "/accounts" 取代（Sprint 11 多账户视图）。
// 旧链接 / 书签自动重定向，避免落到空白页。
export default function AccountRedirectPage(): never {
  redirect("/accounts");
}
