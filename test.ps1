# $body = @{ diet = "veg"; allergens = @("peanut"); city = "Bengaluru"; budget = 500 } | ConvertTo-Json
# $r = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/eval/token -ContentType "application/json" -Body $body
# $r
# Invoke-RestMethod -Uri http://localhost:8000/api/me -Headers @{ Authorization = "Bearer $($r.token)" }

'{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' | Set-Content -Encoding ascii body.json
curl.exe -s -X POST http://localhost:8000/api/eval/token -H "Content-Type: application/json" --data-binary "@body.json"