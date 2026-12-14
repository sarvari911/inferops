up:      ; docker compose up --build -d
down:    ; docker compose down
test:    ; python tests/smoke.py
kill-us: ; docker compose exec sim-us python -c "import urllib.request as u;u.urlopen(u.Request('http://localhost:8000/admin/fault',b'{\"down\":true}',{'Content-Type':'application/json'}))"
