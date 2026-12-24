# Ideias de produto

Rascunho de 24/12/2026. Nada aqui está decidido nem em desenvolvimento.

**Posicionamento:** o Meeplog já faz comparador, histórico e alerta de preço, com 45 lojas. Em vez de competir em número de lojas, dizer *quando e como comprar*, direto no Telegram.

## Prioridade sugerida

1. **Alerta de preço**: botão "🔔 Avisar" na resposta, com um valor ou "menor histórico". Traz a pessoa de volta. Histórico de preços e tabela de usuários já existem.
2. **Veredito no topo**: "🟢 Compre", "🟡 Preço normal" ou "🔴 Espere", com o motivo ("8% acima do menor histórico"). Hoje a conclusão fica para a pessoa.
3. **Canal de ofertas automático**: publicar só quedas reais (novo menor histórico ou 20% abaixo da mediana). Divulga o bot.

O alerta cria o hábito; o veredito e o canal reaproveitam a mesma lógica de "isso é um bom preço?".

## UX e interface

- **Modo inline**: digitar `@gamehuntrbot Wingspan` em qualquer grupo e enviar o preço ali. Cada uso divulga o bot.
- **Busca sem comando**: mandar só "Wingspan", ou um áudio.
- **Foto da caixa ou do código de barras**: para quem está na loja física. Os EANs já são guardados (`game_eans`).
- **Resposta mais curta**: veredito e melhor oferta, com botões "Todas as lojas", "Usados" e "Histórico" (gráfico em imagem).

## Recursos diferentes

- **Montar o carrinho**: a pessoa manda vários jogos e recebe a combinação mais barata, juntando compras na mesma loja para economizar frete. A mais original e a mais difícil, porque depende do frete.
- **Usado vale a pena?**: comparar o usado da Ludopedia com o novo ("só 10% mais barato, prefira o novo").
- **Custo do jogo completo**: base + expansões. O banco já liga expansão ao jogo base (`base_game_id`).
- **"Me surpreenda"**: "até R$ 150, 2 jogadores, leve". Jogadores, duração, peso e nota já estão no banco.
- **Importar lista de desejos** da Ludopedia ou do BGG e vigiar tudo de uma vez.
- **Lista de presente**: link em que amigos marcam o que vão comprar.

## Bastidores

- **Preço no Pix e no cartão**: hoje só o do cartão é usado nas lojas, e a mais barata pode mudar no Pix.
- **Detector de desconto falso**: avisar quando o preço subiu antes da "promoção".
- **Atualização por interesse**: checar mais vezes os jogos com alerta e menos os parados.
- **Painel de saúde**: avisar quando uma loja parar de responder ou o catálogo encolher muito.
- **Buscas sem resultado**: registrar o que as pessoas não acharam, para saber o que melhorar.
- **Mais lojas**: ver `LOJAS.md`.

## Receita

- **Afiliados além da Amazon**, negociando com as lojas menores.
- **Relatório para lojas**: "você está 12% acima do mercado nestes 30 jogos". Podem pagar por isso.
