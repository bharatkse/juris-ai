import { COPY } from "@/constants/copy";

/** What the page says about one integration. */
export interface IntegrationTexts {
  name: string;
  connect: string;
  howItWorks: string;
  notSetUp: string;
  ended: string;
  connected: string;
  disconnectConfirm: string;
  disconnected: string;
  notRevoked: string;
  /** Where the user removes our access themselves. */
  vendorPage: { label: string; url: string };
  unavailable: string;
  notPermitted: string;
  alreadyConnected: string;
  /** What came of the vendor's page (app/api/connections/[integration]/callback). */
  results: Record<string, string>;
}

/**
 * By the API's name. An integration the API has and this list doesn't is not
 * shown: a new one needs its texts here, and nothing else on the page.
 */
export const INTEGRATIONS: Readonly<Record<string, IntegrationTexts>> = {
  gmail: {
    name: "Gmail",
    connect: "Connect Gmail",
    howItWorks: COPY.gmailHowItSends,
    notSetUp: COPY.gmailNotSetUp,
    ended: COPY.gmailEnded,
    connected: COPY.gmailConnected,
    disconnectConfirm: COPY.gmailDisconnectConfirm,
    disconnected: COPY.gmailDisconnected,
    notRevoked: COPY.gmailNotRevoked,
    vendorPage: {
      label: "Open your Google account",
      url: "https://myaccount.google.com/connections",
    },
    unavailable: COPY.gmailUnavailable,
    notPermitted: COPY.gmailNotPermitted,
    alreadyConnected: COPY.gmailAlreadyConnected,
    results: {
      cancelled: COPY.gmailCancelled,
      permission_missing: COPY.gmailPermissionMissing,
      expired: COPY.gmailExpired,
      refused: COPY.gmailRefused,
      unavailable: COPY.gmailUnavailable,
    },
  },
};
