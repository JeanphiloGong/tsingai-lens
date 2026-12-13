package credential

import (
	"crypto/hmac"
	"crypto/pbkdf2"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"strconv"
	"strings"
)

// HashPassword turns a human password into a salted, deliberately expensive password hash
func HashPassword(p string) (string, error) {
	salt := make([]byte, 16)
	if _, e := rand.Read(salt); e != nil {
		return "", e
	}

	digest, e := pbkdf2.Key(sha256.New, p, salt, 600000, 32)
	if e != nil {
		return "", e
	}

	return "pbkdf2_sha256:600000:" + base64.StdEncoding.EncodeToString(salt) + ":" + base64.StdEncoding.EncodeToString(digest), nil
}

// PasswordMatches checks whether a submitted password matches a previously stored password hash
func PasswordMatches(p, encoded string) bool {
	parts := strings.Split(encoded, ":")
	if len(parts) != 4 || parts[0] != "pbkdf2_sha256" {
		return false
	}

	n, e := strconv.Atoi(parts[1])
	if e != nil || n < 100000 || n > 2000000 {
		return false
	}

	salt, e := base64.StdEncoding.DecodeString(parts[2])
	if e != nil {
		return false
	}

	want, e := base64.StdEncoding.DecodeString(parts[3])
	if e != nil || len(want) != 32 {
		return false
	}

	got, e := pbkdf2.Key(sha256.New, p, salt, n, 32)

	return e == nil && hmac.Equal(got, want)
}
