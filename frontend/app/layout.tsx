import type { Metadata } from 'next'
import './globals.css'

export const metadata: Metadata = {
  title: 'Propel Operator Console',
  description: 'Real-time power grid management console',
}

export default function RootLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  )
}
