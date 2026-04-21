import sys
sys.path.append(r'c:\Users\nonos\OneDrive\Desktop\essay\vcpj\literary\literary-portfolio')
from app import app

print("Reference to app:", app)
for rule in app.url_map.iter_rules():
    print(rule)
