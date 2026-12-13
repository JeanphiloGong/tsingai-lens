package challenge

import (
	"crypto/hmac"
	"crypto/sha256"
	"fmt"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/mail"
	"github.com/jackc/pgx/v5/pgxpool"
)

type Service struct {
	pool   *pgxpool.Pool
	secret string
	smtp   mail.SMTPSettings
}

func New(pool *pgxpool.Pool, secret string, smtp mail.SMTPSettings) *Service {
	return &Service{pool: pool, secret: secret, smtp: smtp}
}

func (s *Service) challengeCodeDigest(challengeID, email, purpose, verificationCode string) []byte {
	mac := hmac.New(sha256.New, []byte(s.secret))

	fmt.Fprintf(mac, "%s\x00%s\x00%s\x00%s", challengeID, email, purpose, verificationCode)

	return mac.Sum(nil)
}
