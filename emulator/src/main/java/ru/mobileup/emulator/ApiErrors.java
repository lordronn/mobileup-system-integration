package ru.mobileup.emulator;

import org.springframework.dao.DataAccessException;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.TransactionException;
import org.springframework.web.servlet.resource.NoResourceFoundException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

record ApiError(String code, String message) {}

@RestControllerAdvice
class ApiErrors {
    @ExceptionHandler(ApiException.class)
    ResponseEntity<ApiError> api(ApiException failure) {
        return ResponseEntity.status(failure.status)
                .body(new ApiError(failure.code, failure.getMessage()));
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class})
    ResponseEntity<ApiError> database() {
        return ResponseEntity.status(503).body(new ApiError("UNAVAILABLE", "База данных недоступна"));
    }

    @ExceptionHandler(NoResourceFoundException.class)
    ResponseEntity<ApiError> missingResource() {
        return ResponseEntity.status(404).body(new ApiError("NOT_FOUND", "Ресурс не найден"));
    }
}
