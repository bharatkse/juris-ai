import { redirect } from "next/navigation";

export default function RootDocumentsRedirectPage() {
  redirect("/library");
}
