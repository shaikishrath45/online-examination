from datetime import datetime
from functools import wraps

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    request,
    flash,
    session,
)
from flask_login import login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash

from . import db
from .models import User, Student, Instructor, Exam, Question, Result, StudentAnswer

main_bp = Blueprint("main", __name__)
auth_bp = Blueprint("auth", __name__, template_folder="templates")
student_bp = Blueprint("student", __name__, template_folder="templates")
instructor_bp = Blueprint("instructor", __name__, template_folder="templates")
admin_bp = Blueprint("admin", __name__, template_folder="templates")


def role_required(*roles):
    def decorator(func):
        @wraps(func)
        @login_required
        def wrapper(*args, **kwargs):
            if current_user.role not in roles:
                flash("You are not authorized to access this page.", "danger")
                return redirect(url_for("main.index"))
            return func(*args, **kwargs)

        return wrapper

    return decorator


@main_bp.route("/")
def index():
    return render_template("index.html")


# ---------- AUTH MODULE ----------

@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name")
        email = request.form.get("email")
        password = request.form.get("password")
        role = request.form.get("role")

        if not all([name, email, password, role]):
            flash("All fields are required.", "danger")
            return redirect(url_for("auth.register"))

        if role not in ("student", "instructor"):
            flash("Invalid role selected.", "danger")
            return redirect(url_for("auth.register"))

        existing = User.query.filter_by(email=email).first()
        if existing:
            flash("Email already registered.", "warning")
            return redirect(url_for("auth.register"))

        user = User(
            name=name,
            email=email,
            password_hash=generate_password_hash(password),
            role=role,
        )
        db.session.add(user)
        db.session.flush()

        if role == "student":
            db.session.add(Student(user_id=user.id))
        else:
            db.session.add(Instructor(user_id=user.id))

        db.session.commit()
        flash("Registration successful. Please login.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email")
        password = request.form.get("password")

        user = User.query.filter_by(email=email).first()
        if not user or not check_password_hash(user.password_hash, password):
            flash("Invalid email or password.", "danger")
            return redirect(url_for("auth.login"))

        login_user(user)
        flash("Logged in successfully.", "success")

        if user.role == "student":
            return redirect(url_for("student.dashboard"))
        elif user.role == "instructor":
            return redirect(url_for("instructor.dashboard"))
        elif user.role == "admin":
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("main.index"))

    return render_template("auth/login.html")


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out.", "info")
    return redirect(url_for("main.index"))


# ---------- STUDENT MODULE ----------

@student_bp.route("/dashboard")
@role_required("student")
def dashboard():
    student = current_user.student_profile
    exams = Exam.query.filter_by(is_published=True).all()
    results = Result.query.filter_by(student_id=student.id).all()
    return render_template("student/dashboard.html", exams=exams, results=results)


@student_bp.route("/exams")
@role_required("student")
def exam_list():
    exams = Exam.query.filter_by(is_published=True).all()
    return render_template("student/exam_list.html", exams=exams)


@student_bp.route("/exams/<int:exam_id>", methods=["GET", "POST"])
@role_required("student")
def exam_detail(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    student = current_user.student_profile

    result = Result.query.filter_by(exam_id=exam.id, student_id=student.id).first()
    if not result:
        result = Result(
            exam_id=exam.id,
            student_id=student.id,
            max_score=sum(q.marks for q in exam.questions),
            status="in_progress",
        )
        db.session.add(result)
        db.session.commit()

    if request.method == "POST":
        # handle submission
        def _normalize_bool(val: str) -> str:
            v = (val or "").strip().lower()
            if v in ("true", "t", "1", "yes", "y"):  # treat as True
                return "true"
            if v in ("false", "f", "0", "no", "n"):  # treat as False
                return "false"
            return v

        for question in exam.questions:
            field_name = f"question_{question.id}"
            raw_given = request.form.get(field_name, "")
            given = (raw_given or "").strip()
            answer = StudentAnswer.query.filter_by(
                result_id=result.id, question_id=question.id
            ).first()
            if not answer:
                answer = StudentAnswer(
                    result_id=result.id,
                    question_id=question.id,
                    given_answer=given,
                )
                db.session.add(answer)
            else:
                answer.given_answer = given

            # Auto-evaluate MCQ & True/False
            if question.question_type == "mcq":
                given_norm = (given or "").strip().upper()
                correct_norm = (question.correct_answer or "").strip().upper()
                # Compare first letter so "a" and "A" both match option A
                if given_norm and correct_norm and given_norm[0] == correct_norm[0]:
                    answer.obtained_marks = question.marks
                else:
                    answer.obtained_marks = 0.0
            elif question.question_type == "true_false":
                if _normalize_bool(given) == _normalize_bool(question.correct_answer or ""):
                    answer.obtained_marks = question.marks
                else:
                    answer.obtained_marks = 0.0
            else:
                # descriptive: wait for manual grading
                answer.obtained_marks = None

        result.completed_at = datetime.utcnow()
        # compute score for auto-graded questions
        auto_marks = sum(
            a.obtained_marks or 0.0 for a in result.answers if a.obtained_marks is not None
        )
        result.score = auto_marks
        result.status = "evaluated"
        db.session.commit()
        flash("Exam submitted. Descriptive questions will be graded by instructor.", "success")
        return redirect(url_for("student.results"))

    # duration for timer (in minutes)
    return render_template(
        "student/exam_detail.html", exam=exam, result=result, duration=exam.duration_minutes
    )


@student_bp.route("/results")
@role_required("student")
def results():
    student = current_user.student_profile
    results = Result.query.filter_by(student_id=student.id).all()
    return render_template("student/results.html", results=results)


@student_bp.route("/results/<int:result_id>")
@role_required("student")
def result_detail(result_id):
    student = current_user.student_profile
    result = Result.query.filter_by(id=result_id, student_id=student.id).first_or_404()
    return render_template("student/result_detail.html", result=result)


# ---------- INSTRUCTOR MODULE ----------

@instructor_bp.route("/dashboard")
@role_required("instructor")
def dashboard():
    instructor = current_user.instructor_profile
    exams = Exam.query.filter_by(created_by_id=instructor.id).all()
    return render_template("instructor/dashboard.html", exams=exams)


@instructor_bp.route("/exams")
@role_required("instructor")
def exam_list():
    instructor = current_user.instructor_profile
    exams = Exam.query.filter_by(created_by_id=instructor.id).all()
    return render_template("instructor/exam_list.html", exams=exams)


@instructor_bp.route("/exams/create", methods=["GET", "POST"])
@role_required("instructor")
def create_exam():
    instructor = current_user.instructor_profile
    if request.method == "POST":
        title = request.form.get("title")
        description = request.form.get("description")
        duration = int(request.form.get("duration_minutes") or 0)
        total_marks = int(request.form.get("total_marks") or 0)
        is_published = bool(request.form.get("is_published"))

        exam = Exam(
            title=title,
            description=description,
            duration_minutes=duration,
            total_marks=total_marks,
            created_by_id=instructor.id,
            is_published=is_published,
        )
        db.session.add(exam)
        db.session.commit()
        flash("Exam created successfully. Add questions now.", "success")
        return redirect(url_for("instructor.add_questions", exam_id=exam.id))

    return render_template("instructor/create_exam.html")


@instructor_bp.route("/exams/<int:exam_id>/questions", methods=["GET", "POST"])
@role_required("instructor")
def add_questions(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if exam.creator.user_id != current_user.id:
        flash("You are not allowed to edit this exam.", "danger")
        return redirect(url_for("instructor.exam_list"))

    if request.method == "POST":
        text = request.form.get("text")
        qtype = request.form.get("question_type")
        option_a = request.form.get("option_a")
        option_b = request.form.get("option_b")
        option_c = request.form.get("option_c")
        option_d = request.form.get("option_d")
        correct_answer = request.form.get("correct_answer")
        marks = float(request.form.get("marks") or 0)

        question = Question(
            exam_id=exam.id,
            text=text,
            question_type=qtype,
            option_a=option_a,
            option_b=option_b,
            option_c=option_c,
            option_d=option_d,
            correct_answer=correct_answer,
            marks=marks,
        )
        db.session.add(question)
        db.session.commit()
        flash("Question added.", "success")
        return redirect(url_for("instructor.add_questions", exam_id=exam.id))

    questions = exam.questions
    return render_template("instructor/add_questions.html", exam=exam, questions=questions)


@instructor_bp.route("/exams/<int:exam_id>/results")
@role_required("instructor")
def exam_results(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if exam.creator.user_id != current_user.id:
        flash("Not authorized.", "danger")
        return redirect(url_for("instructor.exam_list"))
    results = exam.results
    return render_template("instructor/exam_results.html", exam=exam, results=results)


@instructor_bp.route("/results/<int:result_id>/grade", methods=["GET", "POST"])
@role_required("instructor")
def grade_result(result_id):
    result = Result.query.get_or_404(result_id)
    exam = result.exam
    if exam.creator.user_id != current_user.id:
        flash("Not authorized.", "danger")
        return redirect(url_for("instructor.exam_list"))

    if request.method == "POST":
        # update marks for descriptive answers
        for answer in result.answers:
            if answer.question.question_type == "descriptive":
                field = f"answer_{answer.id}"
                marks_str = request.form.get(field)
                try:
                    answer.obtained_marks = float(marks_str)
                except (TypeError, ValueError):
                    answer.obtained_marks = 0.0
        # recompute total
        result.score = sum(a.obtained_marks or 0.0 for a in result.answers)
        action = request.form.get("action")
        if action == "publish":
            result.status = "published"
        else:
            result.status = "evaluated"
        db.session.commit()
        flash("Result updated.", "success")
        return redirect(url_for("instructor.exam_results", exam_id=exam.id))

    return render_template("instructor/grade_result.html", result=result)


# ---------- ADMIN MODULE ----------

@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    user_count = User.query.count()
    student_count = Student.query.count()
    instructor_count = Instructor.query.count()
    exam_count = Exam.query.count()
    result_count = Result.query.count()

    avg_score = db.session.query(db.func.avg(Result.score)).scalar() or 0.0

    return render_template(
        "admin/dashboard.html",
        user_count=user_count,
        student_count=student_count,
        instructor_count=instructor_count,
        exam_count=exam_count,
        result_count=result_count,
        avg_score=round(avg_score, 2),
    )


@admin_bp.route("/users")
@role_required("admin")
def users():
    users = User.query.all()
    return render_template("admin/users.html", users=users)


@admin_bp.route("/users/create", methods=["GET", "POST"])
@role_required("admin")
def create_user():
    if request.method == "POST":
        name = request.form.get("name")
        email = request.form.get("email")
        password = request.form.get("password")
        role = request.form.get("role")

        if role not in ("student", "instructor", "admin"):
            flash("Invalid role.", "danger")
            return redirect(url_for("admin.create_user"))

        if User.query.filter_by(email=email).first():
            flash("Email already exists.", "danger")
            return redirect(url_for("admin.create_user"))

        user = User(
            name=name,
            email=email,
            password_hash=generate_password_hash(password),
            role=role,
        )
        db.session.add(user)
        db.session.flush()

        if role == "student":
            db.session.add(Student(user_id=user.id))
        elif role == "instructor":
            db.session.add(Instructor(user_id=user.id))

        db.session.commit()
        flash("User created.", "success")
        return redirect(url_for("admin.users"))

    return render_template("admin/create_user.html")


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@role_required("admin")
def delete_user(user_id):
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash("You cannot delete yourself.", "danger")
        return redirect(url_for("admin.users"))
    db.session.delete(user)
    db.session.commit()
    flash("User deleted.", "info")
    return redirect(url_for("admin.users"))


@admin_bp.route("/reports/exams")
@role_required("admin")
def reports_exams():
    exams = Exam.query.all()
    data = []
    for exam in exams:
        attempts = len(exam.results)
        avg_score = 0.0
        if attempts:
            avg_score = (
                db.session.query(db.func.avg(Result.score))
                .filter(Result.exam_id == exam.id)
                .scalar()
                or 0.0
            )
        data.append(
            {
                "exam": exam,
                "attempts": attempts,
                "avg_score": round(avg_score, 2),
            }
        )
    return render_template("admin/reports_exams.html", data=data)


@admin_bp.route("/reports/students")
@role_required("admin")
def reports_students():
    students = Student.query.all()
    report = []
    for student in students:
        user = student.user
        results = student.results
        attempts = len(results)
        avg_score = 0.0
        if attempts:
            avg_score = sum(r.score for r in results) / attempts
        report.append(
            {
                "student": student,
                "user": user,
                "attempts": attempts,
                "avg_score": round(avg_score, 2),
            }
        )
    return render_template("admin/reports_students.html", report=report)
