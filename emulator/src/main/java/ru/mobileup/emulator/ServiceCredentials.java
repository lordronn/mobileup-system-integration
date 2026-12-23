package ru.mobileup.emulator;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.springframework.stereotype.Component;

@Component
class ServiceCredentials {
    final String callback;
    final URI callbackUrl;
    private final String delivery;
    private final String admin;

    ServiceCredentials(
            @Value("${emulator.delivery-token}") String delivery,
            @Value("${emulator.callback-token}") String callback,
            @Value("${emulator.callback-url}") String callbackUrl,
            @Value("${emulator.admin-token}") String admin,
            Environment environment) {
        this.delivery = requiredToken(delivery);
        this.callback = requiredToken(callback);
        this.admin = admin;
        if (delivery.equals(callback)) {
            throw new IllegalArgumentException("Секреты служебных ролей должны различаться");
        }
        if (environment.acceptsProfiles(Profiles.of("demo", "test"))) {
            requiredToken(admin);
            if (admin.equals(delivery) || admin.equals(callback)) {
                throw new IllegalArgumentException("Требуется отдельный административный секрет");
            }
        }
        this.callbackUrl = URI.create(callbackUrl);
        if (!("http".equals(this.callbackUrl.getScheme()) || "https".equals(this.callbackUrl.getScheme()))
                || this.callbackUrl.getHost() == null || this.callbackUrl.getUserInfo() != null
                || this.callbackUrl.getFragment() != null || this.callbackUrl.getQuery() != null
                || !"/internal/results".equals(this.callbackUrl.getPath())) {
            throw new IllegalArgumentException("Неподдерживаемый адрес callback");
        }
    }

    void authorizeDelivery(String authorization) {
        authorize(authorization, delivery);
    }

    void authorizeAdmin(String authorization) {
        authorize(authorization, admin);
    }

    private static String requiredToken(String token) {
        if (token == null || token.isBlank() || token.codePoints().anyMatch(Character::isWhitespace)
                || token.codePoints().anyMatch(Character::isISOControl)) {
            throw new IllegalArgumentException("Требуется непустой служебный секрет без пробелов");
        }
        return token;
    }

    private static void authorize(String authorization, String expected) {
        if (authorization == null || !authorization.startsWith("Bearer ")
                || authorization.length() <= 7) {
            throw new ApiException(401, "UNAUTHORIZED", "Требуется служебный ключ");
        }
        if (!MessageDigest.isEqual(authorization.substring(7).getBytes(StandardCharsets.UTF_8),
                expected.getBytes(StandardCharsets.UTF_8))) {
            throw new ApiException(403, "FORBIDDEN", "Недостаточно полномочий");
        }
    }
}
