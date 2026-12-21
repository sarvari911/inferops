import httpx

# Test missing messages
r = httpx.post("http://localhost:8080/v1/chat/completions", json={"max_tokens": 5})
print("Missing messages:", r.status_code, r.text[:100])

# Invalid role
r = httpx.post("http://localhost:8080/v1/chat/completions", json={"messages":[{"role":"invalid","content":"hi"}],"max_tokens":5})
print("Invalid role:", r.status_code, r.text[:100])

# max_tokens too large
r = httpx.post("http://localhost:8080/v1/chat/completions", json={"messages":[{"role":"user","content":"hi"}],"max_tokens":5000})
print("max_tokens too large:", r.status_code, r.text[:100])

# max_tokens zero
r = httpx.post("http://localhost:8080/v1/chat/completions", json={"messages":[{"role":"user","content":"hi"}],"max_tokens":0})
print("max_tokens zero:", r.status_code, r.text[:100])

# max_tokens negative
r = httpx.post("http://localhost:8080/v1/chat/completions", json={"messages":[{"role":"user","content":"hi"}],"max_tokens":-1})
print("max_tokens negative:", r.status_code, r.text[:100])

# Empty messages
r = httpx.post("http://localhost:8080/v1/chat/completions", json={"messages":[],"max_tokens":5})
print("Empty messages:", r.status_code, r.text[:100])

# Malformed JSON
r = httpx.post("http://localhost:8080/v1/chat/completions", content='{"messages":[{"role":"user","content":"hi"}],"max_tokens":5', headers={"Content-Type": "application/json"})
print("Malformed JSON:", r.status_code, r.text[:100])