import type { Metadata } from "next";
import { Inter, JetBrains_Mono, Space_Grotesk } from "next/font/google";
import "./globals.css";
import ReduxProvider from "./components/providers/ReduxProvider";
import AuthProvider from "./components/providers/AuthProvider";
import AppShell from "./components/shell/AppShell";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
});

// Both are variable fonts: load each as one file, no weight list. A weight
// list makes several font files per family, which the Turbopack dev server
// fails to resolve ("next/font/google queries have exactly one entry").
const spaceGrotesk = Space_Grotesk({
  variable: "--font-space-grotesk",
  subsets: ["latin"],
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Zucarto",
  description: "Farm intelligence for lenders, agribusinesses and regional teams",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body
        className={`${inter.variable} ${spaceGrotesk.variable} ${jetbrainsMono.variable} antialiased`}
      >
        {/* First tab stop on every page. A dashboard with a long farm list
            is otherwise ~40 tabs deep before the content starts. */}
        <a href="#main" className="skip-link">
          Skip to content
        </a>
        <ReduxProvider>
          <AuthProvider>
            <AppShell>{children}</AppShell>
          </AuthProvider>
        </ReduxProvider>
      </body>
    </html>
  );
}
