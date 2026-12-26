import json, os, re, sys
import requests

LANGUAGE = "Bengali"   # title/description language
PRIVACY = "private"    # change to "public" after the Google audit
MADE_FOR_KIDS = False
DONE_FILE = "uploaded.txt"

def env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"Missing secret: {name}")
    return value

def check(r):
    if not r.ok:
        sys.exit(f"Error {r.status_code}: {r.text[:500]}")
    return r

def access_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": env("YT_CLIENT_ID"),
        "client_secret": env("YT_CLIENT_SECRET"),
        "refresh_token": env("YT_REFRESH_TOKEN"),
        "grant_type": "refresh_token"}, timeout=60)
    return check(r).json()["access_token"]

def next_video(auth):
    done = set()
    if os.path.exists(DONE_FILE):
        done = set(open(DONE_FILE).read().split())
    params = {
        "q": f"'{env('DRIVE_FOLDER_ID')}' in parents and mimeType contains 'video/' and trashed=false",
        "orderBy": "createdTime", "pageSize": 1000,
        "fields": "nextPageToken,files(id,name,mimeType)"}
    while True:
        data = check(requests.get("https://www.googleapis.com/drive/v3/files",
                     headers=auth, params=params, timeout=60)).json()
        for f in data.get("files", []):
            if f["id"] not in done:
                return f
        if "nextPageToken" not in data:
            return None
        params["pageToken"] = data["nextPageToken"]

def metadata(filename):
    name = os.path.splitext(filename)[0]
    prompt = (f"Write YouTube metadata in {LANGUAGE} for a video whose file name is '{name}'. "
              "Do not invent facts. Return JSON with keys title (max 90 characters), "
              "description (string) and tags (array of up to 10 short strings).")
    try:
        r = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
            headers={"x-goog-api-key": env("GEMINI_API_KEY")},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json"}},
            timeout=120)
        r.raise_for_status()
        m = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
        clean = lambda s: re.sub(r"[<>]", "", str(s))
        tags, total = [], 0
        for t in m.get("tags", []):
            t = clean(t).replace(",", " ")
            total += len(t) + 3
            if total > 450:
                break
            tags.append(t)
        return (clean(m["title"])[:100],
                clean(m["description"]).encode()[:4900].decode(errors="ignore"), tags)
    except Exception as e:
        print("AI failed, using file name:", type(e).__name__)
        return name[:100], "", []

def main():
    auth = {"Authorization": "Bearer " + access_token()}
    video = next_video(auth)
    if not video:
        print("No new video in the Drive folder.")
        return
    path = "video.tmp"
    with requests.get(f"https://www.googleapis.com/drive/v3/files/{video['id']}",
                      headers=auth, params={"alt": "media"}, stream=True, timeout=300) as r:
        check(r)
        with open(path, "wb") as out:
            for chunk in r.iter_content(8 * 1024 * 1024):
                out.write(chunk)
    title, description, tags = metadata(video["name"])
    auth = {"Authorization": "Bearer " + access_token()}
    start = check(requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={**auth, "X-Upload-Content-Type": video["mimeType"],
                 "X-Upload-Content-Length": str(os.path.getsize(path))},
        json={"snippet": {"title": title, "description": description,
                          "tags": tags, "categoryId": "22"},
              "status": {"privacyStatus": PRIVACY,
                         "selfDeclaredMadeForKids": MADE_FOR_KIDS}},
        timeout=60))
    with open(path, "rb") as f:
        result = check(requests.put(start.headers["Location"], data=f,
                       headers={**auth, "Content-Type": video["mimeType"]},
                       timeout=3600)).json()
    with open(DONE_FILE, "a") as f:
        f.write(video["id"] + "\n")
    print("Uploaded: https://youtu.be/" + result["id"])

if __name__ == "__main__":
    main()
