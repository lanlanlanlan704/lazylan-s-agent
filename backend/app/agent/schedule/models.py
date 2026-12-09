# 排课数据模型：课程 + 排课记录。
# 一个课程可以有多次上课（每周多条记录）。

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ScheduleCourse(Base):
    """一门可选课程：名称、教师、开课学院、学分、周次。"""

    __tablename__ = "schedule_courses"

    course_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # 任课教师姓名（历史字段，兼容旧库；新代码以 teacher_id 关联 teacher_profiles 为准）
    teacher: Mapped[str] = mapped_column(Text, nullable=False)
    # 任课教师工号，关联 teacher_profiles.teacher_id
    teacher_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 开课学院，关联 departments.department_id；未传时继承任课教师的学院
    department_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    credits: Mapped[float] = mapped_column(Float, nullable=False, default=3.0)
    weeks: Mapped[str] = mapped_column(Text, nullable=False, default="1-16")
    periods_per_week: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=60)  # 最多可容纳人数

    def __repr__(self) -> str:
        return f"<ScheduleCourse {self.course_id} {self.name}>"


class ScheduleEntry(Base):
    """一条排课：某门课在周几的第几节到第几节、在哪个教室。"""

    __tablename__ = "schedule_entries"

    __table_args__ = (
        Index("idx_schedule_entries_day", "weekday", "start_period"),
        Index("idx_schedule_entries_course", "course_id"),
    )

    entry_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[str] = mapped_column(Text, nullable=False)
    weekday: Mapped[int] = mapped_column(Integer, nullable=False)  # 1=周一 … 7=周日
    start_period: Mapped[int] = mapped_column(Integer, nullable=False)
    end_period: Mapped[int] = mapped_column(Integer, nullable=False)
    room: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"<ScheduleEntry {self.entry_id} {self.course_id} 周{self.weekday}>"


class ScheduleChoice(Base):
    """一个学生对一门课的意愿：志愿顺序越小越想上。"""

    __tablename__ = "schedule_choices"

    __table_args__ = (
        Index("idx_schedule_choices_student", "student_id"),
        Index("idx_schedule_choices_course", "course_id"),
    )

    choice_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[str] = mapped_column(Text, nullable=False)
    course_id: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # 1 = 最想上
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"<ScheduleChoice {self.student_id} {self.course_id} p{self.priority}>"


class ScheduleEnrollment(Base):
    """选课结果：学生真正选上的课。学生的「我的课表」= 已选课程对应的排课记录。"""

    __tablename__ = "schedule_enrollments"

    __table_args__ = (
        Index("idx_schedule_enrollments_student", "student_id"),
        Index("idx_schedule_enrollments_course", "course_id"),
    )

    enroll_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[str] = mapped_column(Text, nullable=False)
    course_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"<ScheduleEnrollment {self.student_id} {self.course_id}>"
