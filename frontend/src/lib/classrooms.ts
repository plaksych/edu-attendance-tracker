import type { Classroom, ScheduleItem } from '../api/types'

export function lessonRooms(schedule: ScheduleItem): Classroom[] {
  return [...(schedule.classroom ? [schedule.classroom] : []), ...(schedule.extra_classrooms ?? [])]
}

export function roomNames(schedule: ScheduleItem): string {
  return lessonRooms(schedule).map(room => room.number).join(' · ')
}
