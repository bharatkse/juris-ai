import { type NextRequest, NextResponse } from "next/server";

import { isHiddenSettingsPath, NOT_FOUND_PATH } from "@/config/hidden-pages";
import {
  ACCESS_TOKEN_COOKIE,
  REFRESH_TOKEN_COOKIE,
} from "@/lib/server/auth";

export function middleware(request: NextRequest): NextResponse {
  // Before auth, so a hidden page is a 404 signed in or out.
  if (isHiddenSettingsPath(request.nextUrl.pathname)) {
    return NextResponse.rewrite(new URL(NOT_FOUND_PATH, request.url));
  }

  const hasAccessToken = Boolean(
    request.cookies.get(ACCESS_TOKEN_COOKIE)?.value,
  );
  const hasRefreshToken = Boolean(
    request.cookies.get(REFRESH_TOKEN_COOKIE)?.value,
  );

  if (hasAccessToken || hasRefreshToken) {
    return NextResponse.next();
  }

  const login = request.nextUrl.clone();
  login.pathname = "/login";
  login.search = "";
  login.searchParams.set(
    "next",
    `${request.nextUrl.pathname}${request.nextUrl.search}`,
  );

  return NextResponse.redirect(login);
}

export const config = {
  matcher: [
    "/app/:path*",
    "/settings/:path*",
    "/matters/:path*",
    "/dashboard",
    "/library",
    "/documents",
  ],
};
