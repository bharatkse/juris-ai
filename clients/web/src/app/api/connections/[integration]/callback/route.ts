import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { z } from "zod";

import { CONNECTION_REQUEST_TIMEOUT_MS } from "@/lib/api/timeouts";
import type { ConnectionSignInResult } from "@/types/api";
import { fetchBackend } from "@/lib/server/auth";
import {
  CONNECTION_FLOW_COOKIE,
  isIntegrationName,
  setConnectionFlowCookie,
} from "@/lib/server/connection-flow";

export const dynamic = "force-dynamic";

const postedSchema = z.object({
  state: z.string().min(1).max(4096),
  code: z.string().min(1).max(4096),
});
const finishedSchema = z.object({
  data: z.object({
    result: z.enum([
      "connected",
      "permission_missing",
      "expired",
      "refused",
      "unavailable",
    ] satisfies ConnectionSignInResult[]),
  }),
});

async function finish(request: Request, integration: string): Promise<string> {
  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return "refused";
  }
  const flow = (await cookies()).get(CONNECTION_FLOW_COOKIE)?.value;
  if (!flow) return "expired";
  if (form.has("error")) {
    return form.get("error") === "access_denied" ? "cancelled" : "refused";
  }
  const posted = postedSchema.safeParse({
    state: form.get("state"),
    code: form.get("code"),
  });
  if (!posted.success) return "refused";

  try {
    const response = await fetchBackend(
      `connections/${integration}/finish`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ flow, ...posted.data }),
      },
      undefined,
      CONNECTION_REQUEST_TIMEOUT_MS,
    );
    if (!response.ok) return "unavailable";
    return finishedSchema.parse(await response.json()).data.result;
  } catch {
    return "unavailable";
  }
}

/**
 * Where the vendor's page posts its answer. The request comes from its site, so
 * there is no session and no origin to check: the cookie of `start` says who it
 * is for, and the API checks the rest. Nothing of the answer is kept or shown.
 */
export async function POST(
  request: Request,
  { params }: { params: Promise<{ integration: string }> },
): Promise<NextResponse> {
  const { integration } = await params;
  if (!isIntegrationName(integration)) {
    return new NextResponse(null, { status: 404 });
  }
  const result = await finish(request, integration);
  const response = new NextResponse(null, {
    // So that the browser goes on with a GET, which brings the session again.
    status: 303,
    headers: {
      Location: `/settings/integrations?integration=${integration}&result=${result}`,
      "Cache-Control": "no-store",
      "Referrer-Policy": "no-referrer",
    },
  });
  setConnectionFlowCookie(response, integration, "");
  return response;
}
