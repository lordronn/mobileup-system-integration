package ru.mobileup.cert;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.ResponseEntity;
import org.springframework.web.ErrorResponse;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import java.util.Map;

@RestControllerAdvice
class Errors {
    private static final Logger LOG = LoggerFactory.getLogger(Errors.class);

    @ExceptionHandler(Exception.class)
    ResponseEntity<Map<String, String>> error(Exception ex) {
        ApiError error;
        if (ex instanceof ApiError known) {
            error = known;
        } else if (ex instanceof ErrorResponse response && response.getStatusCode().is4xxClientError()) {
            error = response.getStatusCode().value() == 404 ? ApiError.missing() : ApiError.invalid();
        } else {
            LOG.error("Ошибка обработки запроса: {}", ex.getClass().getSimpleName());
            error = new ApiError(503, "UNAVAILABLE", "Сервис временно недоступен. Повторите позже.");
        }
        return ResponseEntity.status(error.status).body(Map.of("code", error.code, "message", error.getMessage()));
    }
}
