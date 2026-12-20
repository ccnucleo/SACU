import { useState, useEffect, lazy, Suspense } from 'react'
import { Navbar } from './core/components/Navbar'
import { Hero } from './core/components/Hero'
import { Footer } from './core/components/Footer'
import { NotificationToast } from './core/components/NotificationToast'
import { LoadingFallback } from './core/components/LoadingFallback'
import { useFaculties } from './features/repositorio/hooks/useFaculties'
import { useMaterials } from './features/repositorio/hooks/useMaterials'
import { useDriveCourses } from './features/repositorio/hooks/useDriveCourses'
import { useUIStore, getViewFromUrl } from './core/store/useUIStore'
import { Material } from './core/types'

// Code splitting & Lazy Loading of feature modules
const RepositorioFeature = lazy(() => import('./features/repositorio/RepositorioFeature'))
const ProfesorFeature = lazy(() => import('./features/profesor/ProfesorFeature'))

export default function App() {
  const [scrolled, setScrolled] = useState(false)
  // Default faculty selected is always 'sistemas' (FIIS)
  const [selectedFaculty, setSelectedFaculty] = useState<string>('sistemas')
  const [searchQuery, setSearchQuery] = useState('')
  const [selectedCourse, setSelectedCourse] = useState<string | null>(() => {
    if (typeof window === 'undefined') return null
    const params = new URLSearchParams(window.location.search)
    return params.get('curso') || params.get('course')
  })

  const activeView = useUIStore((state) => state.activeView)
  const setUploadModal = useUIStore((state) => state.setUploadModal)
  const setToast = useUIStore((state) => state.setToast)

  const { data: faculties = [] } = useFaculties()
  const { data: materials = [] } = useMaterials({ faculty: selectedFaculty })
  const { totalCourses: driveTotalCourses = 0, totalFiles: driveTotalFiles = 0 } = useDriveCourses(selectedFaculty)

  // Listener para sincronización con los botones de Navegación del Navegador (Atrás/Adelante)
  useEffect(() => {
    function handleUrlSync() {
      const view = getViewFromUrl()
      useUIStore.getState().setActiveView(view, false)

      const params = new URLSearchParams(window.location.search)
      const courseFromUrl = params.get('curso') || params.get('course')
      setSelectedCourse(courseFromUrl)
    }

    window.addEventListener('popstate', handleUrlSync)
    window.addEventListener('hashchange', handleUrlSync)
    return () => {
      window.removeEventListener('popstate', handleUrlSync)
      window.removeEventListener('hashchange', handleUrlSync)
    }
  }, [])

  useEffect(() => {
    function handleScroll() {
      setScrolled(window.scrollY > 20)
    }
    window.addEventListener('scroll', handleScroll)
    return () => window.removeEventListener('scroll', handleScroll)
  }, [])

  function handleSelectCourse(courseId: string | null) {
    setSelectedCourse(courseId)
    if (typeof window !== 'undefined') {
      const url = new URL(window.location.href)
      if (courseId) {
        url.searchParams.set('curso', courseId)
      } else {
        url.searchParams.delete('curso')
        url.searchParams.delete('course')
      }
      window.history.pushState({}, '', url.pathname + url.search)
    }
  }

  function handleDownload(m: Material) {
    setToast(`Iniciando descarga: ${m.title}`)
    if (m.file_url) {
      window.open(m.file_url, '_blank')
    }
  }

  // System stats summary: prefer repository-wide scanned files and courses totals
  const totalMaterials = driveTotalFiles > 0 ? driveTotalFiles : materials.length
  const totalCourses = driveTotalCourses > 0 ? driveTotalCourses : new Set(materials.map(m => m.course)).size

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col font-sans text-slate-800 antialiased selection:bg-indigo-500 selection:text-white">
      {/* Header Navigation */}
      <Navbar
        faculties={faculties}
        selectedFaculty={selectedFaculty}
        onFacultySelect={(id) => {
          setSelectedFaculty(id)
          handleSelectCourse(null)
        }}
        onResetCourse={() => handleSelectCourse(null)}
        onOpenUpload={() => setUploadModal(true)}
      />

      {/* Hero section on Repositorio view when no specific course selected */}
      {activeView === 'repositorio' && !selectedCourse && (
        <Hero
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          faculties={faculties}
          selectedFaculty={selectedFaculty}
          onFacultySelect={(id) => {
            setSelectedFaculty(id)
            handleSelectCourse(null)
          }}
          totalMaterials={totalMaterials}
          totalCourses={totalCourses}
        />
      )}

      {/* Lazy Loaded Feature Views inside Suspense */}
      <div className="flex-1">
        <Suspense fallback={<LoadingFallback />}>
          {activeView === 'repositorio' && (
            <RepositorioFeature
              selectedFaculty={selectedFaculty}
              searchQuery={searchQuery}
              selectedCourse={selectedCourse}
              onSelectCourse={handleSelectCourse}
              onDownload={handleDownload}
            />
          )}

          {activeView === 'profesor' && <ProfesorFeature />}
        </Suspense>
      </div>

      {/* Footer */}
      <Footer />

      {/* Global Notification Toast */}
      <NotificationToast />
    </div>
  )
}
