package ru.mobileup.cert;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.ResponseEntity;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.web.bind.annotation.*;
import tools.jackson.databind.JsonNode;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.Base64;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

import static ru.mobileup.cert.Model.User;

@RestController
@RequestMapping("/api/session")
class Sessions {
    private record Session(User user, Instant expires) {}
    private final Map<String, Session> sessions = new ConcurrentHashMap<>();
    private final SecureRandom random = new SecureRandom();
    private final String password;
    private final String callback;

    Sessions(@Value("${DEMO_PASSWORD}") String password, @Value("${CALLBACK_TOKEN}") String callback,
             @Value("${DELIVERY_TOKEN}") String delivery) {
        if (password.isBlank() || callback.isBlank() || delivery.isBlank()
                || password.equals(callback) || password.equals(delivery) || callback.equals(delivery)) {
            throw new IllegalArgumentException("Для стенда нужны три различных непустых секрета.");
        }
        this.password = password;
        this.callback = callback;
    }

    private static boolean matches(String expected, String supplied) {
        return MessageDigest.isEqual(expected.getBytes(StandardCharsets.UTF_8), supplied.getBytes(StandardCharsets.UTF_8));
    }

    private static String token(HttpServletRequest req) {
        String auth = req.getHeader("Authorization");
        if (auth == null || !auth.startsWith("Bearer ")) throw ApiError.unauthorized();
        return auth.substring(7);
    }

    void callback(HttpServletRequest req) {
        if (!matches(callback, token(req))) throw ApiError.unauthorized();
    }

    User require(HttpServletRequest req, String role, String... allowedQuery) {
        User user = current(req);
        if (!user.role().equals(role)) throw new ApiError(403, "FORBIDDEN", "Недостаточно прав для действия.");
        if (!Set.of(allowedQuery).containsAll(req.getParameterMap().keySet())
                || req.getParameterMap().values().stream().anyMatch(v -> v.length != 1)) throw ApiError.invalid();
        return user;
    }

    @PostMapping
    Map<String, Object> login(HttpServletRequest req) {
        if (req.getQueryString() != null) throw ApiError.invalid();
        JsonNode body = Input.body(req, "username", "password");
        String username = Input.string(body, "username");
        if (!matches(password, Input.string(body, "password"))) throw ApiError.unauthorized();
        User user;
        if (username.matches("user(0[1-9]|1[0-6])")) {
            user = new User(username, "Инициатор " + username.substring(4), "INITIATOR");
        } else if (username.matches("operator0[1-4]")) {
            user = new User(username, "Оператор " + username.substring(8), "OPERATOR");
        } else throw ApiError.unauthorized();
        byte[] bytes = new byte[32];
        random.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        sessions.put(token, new Session(user, Instant.now().plusSeconds(43200)));
        return Map.of("token", token, "user", user);
    }

    @GetMapping
    User current(HttpServletRequest req) {
        Session session = sessions.get(token(req));
        if (session == null || !session.expires().isAfter(Instant.now())) throw ApiError.unauthorized();
        return session.user();
    }

    @DeleteMapping
    ResponseEntity<Void> logout(HttpServletRequest req) {
        current(req);
        sessions.remove(token(req));
        return ResponseEntity.noContent().build();
    }

    @Scheduled(fixedDelay = 60000)
    void expire() {
        Instant now = Instant.now();
        sessions.values().removeIf(s -> !s.expires().isAfter(now));
    }
}
