import { useState, useEffect } from 'react'
import { DriveCourseInfo, fetchDriveCatalogIndex } from '../services/courseDriveService'

export function useDriveCourses(faculty: string = 'sistemas') {
  const [driveCourses, setDriveCourses] = useState<DriveCourseInfo[]>([])
  const [totalCourses, setTotalCourses] = useState<number>(0)
  const [totalFiles, setTotalFiles] = useState<number>(0)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setDriveCourses([])
    setTotalCourses(0)
    setTotalFiles(0)

    fetchDriveCatalogIndex(faculty)
      .then((indexData) => {
        if (cancelled) return
        if (indexData) {
          setDriveCourses(indexData.courses || [])
          setTotalCourses(indexData.total_courses || 0)
          setTotalFiles(indexData.total_files || 0)
        }
        setLoading(false)
      })
      .catch((err) => {
        console.error('Error fetching drive catalog index:', err)
        if (!cancelled) {
          setLoading(false)
        }
      })

    return () => {
      cancelled = true
    }
  }, [faculty])

  return { driveCourses, totalCourses, totalFiles, loading }
}
