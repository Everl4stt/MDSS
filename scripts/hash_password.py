from passlib.context import CryptContext

pwd_context = CryptContext(schemes=["bcrypt_sha256"], deprecated="auto")
pd_hash = pwd_context.hash("admin123")
print(pd_hash)