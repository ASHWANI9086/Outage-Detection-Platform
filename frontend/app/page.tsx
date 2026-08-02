import dynamic from 'next/dynamic'

// Must be a client component and dynamically imported to avoid SSR leaflet window errors
const Dashboard = dynamic(() => import('@/components/Dashboard'), {
  ssr: false,
})

export default function Page() {
  return (
    <main className="h-screen w-full bg-background flex flex-col overflow-hidden">
      <Dashboard />
    </main>
  )
}
