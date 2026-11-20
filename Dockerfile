FROM python:3.12-slim
WORKDIR /srv/attendance
ENV PYTHONUNBUFFERED=1 ATTENDANCE_DB=/data/attendance.sqlite
COPY requirements-campus.txt .
RUN pip install --no-cache-dir -r requirements-campus.txt && useradd --create-home --uid 10001 campus && mkdir /data && chown campus:campus /data
COPY campus ./campus
USER campus
EXPOSE 8000
CMD ["gunicorn", "--workers", "2", "--access-logfile", "-", "--bind", "0.0.0.0:8000", "campus:create_app()"]
