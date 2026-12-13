package mail

import (
	"context"
	"crypto/tls"
	"fmt"
	"log/slog"
	"net"
	"net/mail"
	"net/smtp"
	"strings"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
)

// SMTPSettings belongs to this concrete transport, not to the email-proof model
type SMTPSettings struct {
	Address  string
	From     string
	Username string
	Password string
	TLSMode  string
}

// Send delivers a Lens verification code within the request deadline.
func (s SMTPSettings) Send(ctx context.Context, email, purpose, verificationCode string) error {
	from, err := mail.ParseAddress(s.From)
	if err != nil {
		return err
	}

	host, _, err := net.SplitHostPort(s.Address)
	if err != nil {
		return err
	}

	// Select the configured transport before connecting; plaintext is local-only.
	switch s.TLSMode {
	case "tls", "starttls":
	case "none":
		if ip := net.ParseIP(host); ip == nil || !ip.IsLoopback() {
			return fmt.Errorf("plaintext SMTP requires loopback")
		}
	default:
		return fmt.Errorf("invalid SMTP_TLS_MODE")
	}

	dial := net.Dialer{Timeout: 5 * time.Second}

	conn, err := dial.DialContext(ctx, "tcp", s.Address)
	if err != nil {
		return err
	}

	defer conn.Close()

	deadline := time.Now().Add(5 * time.Second)
	if requestDeadline, ok := ctx.Deadline(); ok && requestDeadline.Before(deadline) {
		deadline = requestDeadline
	}
	if err = conn.SetDeadline(deadline); err != nil {
		return err
	}

	tlsConfig := &tls.Config{ServerName: host, MinVersion: tls.VersionTLS12}
	if s.TLSMode == "tls" {
		// Implicit TLS completes its handshake before reading the SMTP greeting.
		tlsConn := tls.Client(conn, tlsConfig)
		if err = tlsConn.HandshakeContext(ctx); err != nil {
			return err
		}
		conn = tlsConn
	}

	client, err := smtp.NewClient(conn, host)
	if err != nil {
		return err
	}

	defer client.Close()

	// STARTTLS upgrades an SMTP connection before any credentials are submitted.
	if s.TLSMode == "starttls" {
		if err = client.StartTLS(tlsConfig); err != nil {
			return err
		}
	}

	if s.Username != "" {
		if err = client.Auth(smtp.PlainAuth("", s.Username, s.Password, host)); err != nil {
			return err
		}
	}
	if err = client.Mail(from.Address); err != nil {
		return err
	}
	if err = client.Rcpt(email); err != nil {
		return err
	}

	writer, err := client.Data()
	if err != nil {
		return err
	}

	messageID := fmt.Sprintf("<%s@%s>", credential.RandomID(), from.Address[strings.LastIndexByte(from.Address, '@')+1:])
	_, err = fmt.Fprintf(writer,
		"Date: %s\r\n"+
			"Message-ID: %s\r\n"+
			"From: %s\r\nTo: %s\r\n"+
			"Subject: Lens %s code\r\n"+
			"MIME-Version: 1.0\r\nContent-Type: text/plain; charset=UTF-8\r\n"+
			"\r\n Your Lens %s code is %s. It expires in 10 minutes.\r\n",
		time.Now().Format(time.RFC1123Z), messageID, s.From, email, purpose, purpose, verificationCode)
	if err != nil {
		return err
	}

	// Closing DATA waits for the provider's acceptance, not the recipient's delivery.
	if err = writer.Close(); err != nil {
		return err
	}
	slog.Info("verification email accepted by SMTP", "message_id", messageID, "purpose", purpose)
	return nil
}
