import json
import re
import tempfile
import time
import unittest
from pathlib import Path

from campus import create_app


class AttendanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = create_app(dict(TESTING=True, SECRET_KEY="test-" * 10,
                                   SESSION_COOKIE_SECURE=False, DATABASE=str(Path(tmp.name) / "test.sqlite")))
        self.client = self.app.test_client()
        self.runner = self.app.test_cli_runner()
        for email in ("teacher@example.test", "other@example.test"):
            result = self.runner.invoke(args=["create-user", email,"--name","Test Teacher","--password","password-for-test"])
            self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.client.get("/api/students").status_code, 401)
        self.assertEqual(self.send("post","/login",{"email":"teacher@example.test","password":"invalid"},signed=False).status_code,403)
        self.sign_in("teacher@example.test")

    def token(self):
        return re.search(rb'name="csrf-token" content="([^"]+)', self.client.get("/").data)[1].decode()

    def send(self, method, path, values, signed=True, token=None):
        return self.client.open("/api" + path,method=method.upper(),json=values,
                                headers={"X-CSRF-Token": token or self.token()} if signed else {})

    def sign_in(self, email):
        self.assertEqual(self.send("post","/login",{"email":email,"password":"password-for-test"}).status_code,200)

    def test_session_review_and_exports(self):
        created=self.send("post","/students",{"name":"Synthetic Student","id_code":"S-1"})
        self.assertEqual(created.status_code,201)
        self.assertEqual(self.send("post","/students",{"name":"Duplicate","id_code":"S-1"}).status_code,409)
        student=self.client.get("/api/students").json["items"][0]["id"]
        self.assertEqual(self.send("patch",f"/students/{student}",{"name":"Edited","id_code":"S-1","active":True}).status_code,200)
        cid=self.send("post","/classes",{"name":"Engineering","module":"Statistics"}).json["id"]
        self.assertEqual(self.send("post",f"/classes/{cid}/enrollment",{"ids":[student,student]}).status_code,200)
        session=self.send("post","/sessions",{"class_id":cid,"day":"2026-11-20","start":"10:00","end":"11:00"}).json["id"]
        base=f"/sessions/{session}"
        token=self.token()
        for state in ["active","active","completed"]:
            self.assertEqual(self.send("patch",base,{"state":state},token=token).status_code,200)
        self.assertEqual(self.send("patch",base,{"state":"finalized"},token=token).status_code,409)
        roster=self.client.get("/api"+base).json["records"]
        self.assertEqual([row["status"] for row in roster],["Pending review"])
        for _ in range(2):
            self.assertEqual(self.send("patch",base+"/records",{"ids":[student,student],"status":"Present"},token=token).status_code,200)
        self.assertEqual(self.send("patch",base,{"state":"finalized"},token=token).status_code,200)
        self.assertEqual(self.send("patch",base+"/records",{"ids":[student],"status":"Late"},token=token).status_code,409)
        self.assertEqual(self.send("patch",base+"/records",{"ids":[student],"status":"Late","reason":"Timestamp checked"},token=token).status_code,200)
        result=self.client.get("/api"+base).json
        self.assertEqual(len([row for row in result["audit"] if row["student_id"]]),2)
        for kind, prefix in (("csv",b"\xef\xbb\xbfSession"),("xlsx",b"PK"),("pdf",b"%PDF")):
            response=self.client.get("/api/reports/"+kind+f"?session_id={session}")
            self.assertEqual(response.status_code,200)
            self.assertTrue(response.data.startswith(prefix))
            response.close()
        self.assertEqual(self.client.get("/api/reports/csv?class_id=invalid").status_code,400)
        self.sign_in("other@example.test")
        self.assertEqual(self.client.get("/api"+base).status_code,404)
        self.assertEqual(self.send("post",f"/classes/{cid}/enrollment",{"ids":[student]}).status_code,404)
        self.assertEqual(self.client.get("/api/students").json["total"],0)

    def test_firebase_roster_migration(self):
        source = Path(self.app.config["DATABASE"]).with_name("firebase.json")
        source.write_text(json.dumps({"Students": {"17": {
            "name": "Legacy Student", "email": "", "classes": {"Calculus": 5},
            "password": "discarded", "embeddings": [0.1, 0.2],
        }}}))
        args = ["import-legacy-roster", "teacher@example.test", str(source), "--module", "Mathematics"]
        result = self.runner.invoke(args=args)
        self.assertEqual(result.exit_code, 0, result.output)
        row = self.client.get("/api/students").json["items"][0]
        self.assertEqual(row["id_code"], "17")
        self.assertEqual(self.client.get("/api/students/" + str(row["id"])).json["history"], [])
        self.assertEqual(self.client.get("/api/classes").json["items"][0]["count"], 1)
        self.assertNotEqual(self.runner.invoke(args=args).exit_code, 0)
        self.assertEqual(self.client.get("/api/students").json["total"], 1)

    def test_camera_enrollment_and_check_in(self):
        self.app.config["FACE_EMBEDDER"] = {
            "reference": [1, 0, 0], "scan-1": [.99, .01, 0],
            "scan-2": [.99, 0, .01], "other": [0, 1, 0],
            "angle-reference": [.6, .8, 0], "angle-scan": [.6, .8, .01],
        }.__getitem__
        self.assertEqual(self.send("post", "/students", {
            "students": [{"name": "Student A", "id_code": "S1"}, {"name": "Student B", "id_code": "S2"}],
        }).status_code, 201)
        first, second = [row["id"] for row in self.client.get("/api/students").json["items"]]
        face = f"/students/{first}/face"
        self.assertEqual(self.send("post", face, {"consent": True, "frame": "reference"}).status_code, 404)
        self.app.config["CAMERA_CHECK_IN"] = True
        self.assertEqual(self.send("post", face, {"frame": "reference"}).status_code, 400)
        self.assertEqual(self.send("post", face, {"consent": True, "frame": "reference"}).status_code, 200)

        cid = self.send("post", "/classes", {"name": "Camera class", "module": "Testing"}).json["id"]
        self.send("post", f"/classes/{cid}/enrollment", {"ids": [first, second]})
        sid = self.send("post", "/sessions", {"class_id": cid, "day": "2026-11-20", "start": "10:00", "end": "11:00"}).json["id"]
        base = f"/sessions/{sid}"
        scan = {"frames": ["scan-1", "scan-2"]}
        self.assertEqual(self.send("post", base + "/camera", scan).status_code, 409)
        self.send("patch", base, {"state": "active"})
        self.assertEqual(self.send("post", base + "/camera", {"frames": ["scan-1", "other"]}).json["result"], "uncertain")
        angle_scan = {"frames": ["angle-reference", "angle-scan"]}
        self.assertEqual(self.send("post", base + "/camera", angle_scan).json["result"], "uncertain")
        self.assertEqual(self.send("post", face, {
            "consent": True, "frames": ["reference", "angle-reference"],
        }).status_code, 200)
        self.assertEqual(self.send("post", base + "/camera", angle_scan).json["result"], "present")
        self.assertEqual(self.send("post", base + "/camera", scan).json["result"], "recorded")
        result = self.client.get("/api" + base).json
        self.assertEqual([(row["status"], row["method"]) for row in result["records"]],
                         [("Present", "Camera check-in"), ("Pending review", None)])
        self.assertEqual(sum(row["reason"] == "Camera check-in" for row in result["audit"]), 1)
        self.send("patch", base + "/records", {"ids": [first], "status": "Late"})
        self.assertEqual(self.send("post", base + "/camera", scan).json["result"], "reviewed")
        self.assertEqual(self.client.get("/api" + base).json["records"][0]["method"], "Teacher recorded")
        self.assertEqual(self.send("delete", face, {}).status_code, 200)
        self.assertFalse(self.client.get("/api/students/" + str(first)).json["face_enrolled"])
        self.assertEqual(self.send("post", base + "/camera", scan).status_code, 409)

    def test_class_deletion_and_archive(self):
        self.send("post", "/students", {"name": "Student", "id_code": "S1"})
        student = self.client.get("/api/students").json["items"][0]["id"]
        temporary = self.send("post", "/classes", {"name": "Temporary", "module": "Test"}).json["id"]
        self.send("post", f"/classes/{temporary}/enrollment", {"ids": [student]})
        self.assertEqual(self.send("delete", f"/classes/{temporary}", {}).status_code, 200)
        self.assertEqual(self.client.get(f"/api/students/{student}").status_code, 200)

        retained = self.send("post", "/classes", {"name": "Retained", "module": "Test"}).json["id"]
        session = {"class_id": retained, "day": "2026-11-20", "start": "10:00", "end": "11:00"}
        self.assertEqual(self.send("post", "/sessions", session).status_code, 201)
        self.assertEqual(self.send("delete", f"/classes/{retained}", {}).status_code, 409)
        self.assertEqual(self.send("patch", f"/classes/{retained}", {"archived": True}).status_code, 200)
        self.assertEqual(self.client.get("/api/classes").json["items"][0]["archived"], 1)
        self.assertEqual(self.send("post", "/sessions", session).status_code, 409)
        self.assertEqual(len(self.client.get("/api/sessions").json["items"]), 1)
        self.assertEqual(self.send("patch", f"/classes/{retained}", {"archived": False}).status_code, 200)
        self.assertEqual(self.send("post", "/sessions", session).status_code, 201)

    def test_large_rosters(self):
        for count in (50,170,300):
            with self.subTest(count=count):
                people=[{"id_code":f"{count}-{n}","name":f"Person {count}-{n:03}"} for n in range(count)]
                self.assertEqual(self.send("post","/students",{"students":people}).status_code,201)
                mark=time.perf_counter()
                ids=[]
                for page in range(1,(count+24)//25+1):
                    result=self.client.get(f"/api/students?q=Person+{count}-&page={page}").json
                    self.assertEqual(result["total"],count)
                    self.assertLessEqual(len(result["items"]),25)
                    ids.extend(item["id"] for item in result["items"])
                cid=self.send("post","/classes",{"name":f"Cohort {count}","module":"Engineering"}).json["id"]
                self.assertEqual(self.send("post",f"/classes/{cid}/enrollment",{"ids":ids}).status_code,200)
                sid=self.send("post","/sessions",{"class_id":cid,"day":"2026-11-20","start":"10:00","end":"11:00"}).json["id"]
                self.assertEqual(self.send("patch",f"/sessions/{sid}",{"state":"active"}).status_code,200)
                self.assertEqual(len(self.client.get(f"/api/sessions/{sid}").json["records"]),count)
                self.assertEqual(self.send("patch",f"/sessions/{sid}/records",{"ids":ids,"status":"Present"}).status_code,200)
                print(f"{count} students: {1000*(time.perf_counter()-mark):.1f} ms for paging, enrollment, session setup and bulk update")


if __name__ == "__main__":
    unittest.main()
