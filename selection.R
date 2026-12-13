library(ggplot2)

options(scipen = 5)

# Lectura de datos y ordenación por orden real de ejecución
selection <- read.csv("resultados_experimento_default.csv")

df_iter <- subset(selection, implementacion == "iterativa")
df_rec  <- subset(selection, implementacion == "recursiva")

summary(df_iter$tiempo_us)
summary(df_rec$tiempo_us)

ggplot(selection, aes(x = tamano_entrada, y = (tiempo_us), color = implementacion)) +
  geom_point(alpha = 0.5) +
  labs(
    title = "Rendiment: Iteratiu vs. Recursiu",
    x = "Mida de la entrada (n)",
    y = "Temps en us",
    color = "Implementació"
  ) +
  theme_minimal()

ggplot(selection, aes(x = tamano_entrada, y = sqrt(tiempo_us), color = implementacion)) +
  geom_point(alpha = 0.5) +
  labs(
    title = "Rendiment: Iteratiu vs. Recursiu",
    x = "Mida de la entrada (n)",
    y = "sqrt(Temps en us)",
    color = "Implementació"
  ) +
  theme_minimal()


# Modelo original M1 (con todos los datos)
M1 <- lm(sqrt(tiempo_us) ~ tamano_entrada * implementacion, data = selection)
summary(M1)

# Detección automática de los pares atípicos (|rstandard| > 3)
outliers_idx  <- which(abs(rstandard(M1)) > 3)
ids_atipics   <- unique(selection$id_entrada[outliers_idx])
selection_net <- subset(selection, !(id_entrada %in% ids_atipics))

cat("IDs eliminados:", sort(ids_atipics), "| Filas restantes:", nrow(selection_net), "\n")

# Modelo limpio M2
M2 <- lm(sqrt(tiempo_us) ~ tamano_entrada * implementacion, data = selection_net)
summary(M2)
confint(M2)

# Diagnóstico visual de M2
par(mfrow = c(2, 2))
plot(M2, c(2, 1))
hist(rstandard(M2), main = "Histograma residus (M2)", font.main = 1)
plot(rstandard(M2), type = "l", main = "Ordre residus (M2)")

# 6. PREDICCIONES CON EL MODELO M2 (Valores puntuales e Intervalos de Confianza)
# Definimos nuevos tamaños de entrada para predecir (dentro y fuera del rango)
nous_dades <- expand.grid(
  tamano_entrada = c(5000, 15000, 25000, 30000),
  implementacion = c("iterativa", "recursiva")
)

# Calculamos la predicción en la escala transformada sqrt(tiempo_us)
pred_sqrt <- predict(M2, newdata = nous_dades, interval = "confidence", level = 0.95)

# GRÁFICO DE PREDICCIÓN: Añadimos la predicción en escala sqrt a nous_dades para poder dibujarla
nous_dades$sqrt_pred <- pred_sqrt[, "fit"]

ggplot(selection_net, aes(x = tamano_entrada, y = sqrt(tiempo_us), color = implementacion)) +
  geom_point(alpha = 0.35, size = 1.5) +
  geom_point(data = nous_dades, aes(y = sqrt_pred), shape = 18, size = 4, color = "black") +
  labs(
    title = "Model lineal ajustat (M2): Dades reals vs. Prediccions",
    subtitle = "Les línies discontínues mostren la tendència del model i els rombes negres les prediccions",
    x = "Mida de l'entrada (n)",
    y = "sqrt(Temps en us)",
    color = "Implementació"
  ) +
  theme_minimal()

