import type { Metadata } from "next";
import { AuthProvider } from "@/components/AuthProvider";
import { Layout } from "@/components/Layout";
import "@/styles/globals.css";

export const metadata: Metadata = {
  title: "AI Corporate Contract Generator",
  description: "RAG-powered legal document assembly with human-in-the-loop review",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <AuthProvider>
          <Layout>{children}</Layout>
        </AuthProvider>
      </body>
    </html>
  );
}
