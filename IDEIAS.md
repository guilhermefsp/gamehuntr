# Ideias de produto

Rascunho de 24/12/2026, atualizado em 25/12/2026. Nada aqui está decidido nem em desenvolvimento.

**Posicionamento:** o Meeplog já faz comparador, histórico e alerta de preço, com 45 lojas. Em vez de competir em número de lojas, dizer *quando e como comprar*, direto no Telegram.

**Diferencial que já existe:** o preço dos anúncios da Ludopedia, de todos os vendedores e com histórico de novo e usado. Vale destacar mais (ver "Ludopedia").

## Prioridade sugerida

1. **Alerta de preço**: botão "🔔 Avisar" na resposta, com um valor ou "menor histórico". Traz a pessoa de volta. Histórico de preços e tabela de usuários já existem.
2. **Veredito no topo**: "🟢 Compre", "🟡 Preço normal" ou "🔴 Espere", com o motivo ("8% acima do menor histórico"). Hoje a conclusão fica para a pessoa.
3. **Canal de ofertas**: poucos posts, só quedas reais (novo menor histórico ou 20% abaixo da mediana). Divulga o bot. Já existem vários canais do nicho (ver "Concorrentes"), então repassar oferta não basta.

O alerta sozinho não diferencia: o Compara Jogos também tem bot com alertas (testar o `@infobgbot`). O diferencial seria juntar alerta, veredito, usados e cupom.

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
- **Importar lista de desejos** da Ludopedia ou do BGG e vigiar tudo de uma vez. Na Ludopedia, a API oficial permite (ver "Ludopedia").
- **Cupom dentro do alerta**: avisar quem segue o jogo quando ele fica mais barato com cupom (ver "Cupons").
- **Lista de presente**: link em que amigos marcam o que vão comprar.

## Bastidores

- **Preço no Pix e no cartão**: hoje só o do cartão é usado nas lojas, e a mais barata pode mudar no Pix.
- **Detector de desconto falso**: avisar quando o preço subiu antes da "promoção".
- **Atualização por interesse**: checar mais vezes os jogos com alerta e menos os parados.
- **Painel de saúde**: avisar quando uma loja parar de responder ou o catálogo encolher muito.
- **Buscas sem resultado**: registrar o que as pessoas não acharam, para saber o que melhorar.
- **Mais lojas**: ver `LOJAS.md`.

## Cupons

Hoje o bot não trata cupons, então o preço final pode ser menor que o mostrado. Não achamos campo de cupom na documentação da API da Amazon, nem API de cupons para afiliados do Mercado Livre.

- **Cadastro manual**: loja, código, desconto, compra mínima, teto, validade, link e jogos participantes (muitos valem só para "produtos selecionados").
- **Exemplo de aviso** (valores fictícios): "Azul, da sua lista, por R$ 160 com o cupom X. Outras lojas: a partir de R$ 189. Menor preço já visto: R$ 172."
- **Não misturar** preço com cupom no histórico nem no ranking.
- **Apagar ao vencer**, mostrar "pode esgotar" e a data da última conferência.
- **Cupom próprio nas lojas** (ex.: `GAMEHUNTR5`): dá desconto e permite à loja contar as vendas indicadas, mesmo sem programa de afiliados.

## Ludopedia

**Hoje:** o GameHuntr lê a página pública de anúncios de cada jogo. Cobre todos os vendedores, com leilões. Risco: quebra se a página mudar, e a Ludopedia bloqueia excesso de acessos.

**Como o Ludofertas parece fazer** (deduzido do código público do site): cada vendedor autoriza o acesso por OAuth, e o site lê os anúncios dele pela API oficial.

- A API só mostra a loja de quem autorizou, sem busca geral de anúncios e sem leilões em `/produtos`.
- Exige a permissão `loja:produtos`, que é de ver **e alterar** produtos. Pode assustar vendedores.

**Ideias:**

1. Manter a leitura atual: trocar pela API reduziria muito a cobertura.
2. Escrever para `api@ludopedia.com.br` e pedir acesso de leitura aos anúncios públicos. Argumento: o GameHuntr manda compradores para eles.
3. Oferecer a conexão para importar coleção e lista de desejos (`/colecao`), sem pedir permissão de loja. A pessoa conecta uma vez e os alertas ficam prontos.

Documentação: https://ludopedia.com.br/api/documentacao.html

## Receita

- **Afiliados ou cupom próprio com as lojas já cadastradas**: tentar primeiro. Os preços já estão no bot e não há dependência do Mercado Livre.
- **Afiliados do Mercado Livre**: ver abaixo.
- **Relatório para lojas**: "você está 12% acima do mercado nestes 30 jogos". Podem pagar por isso.

### Afiliados do Mercado Livre

Os termos oficiais não puderam ser abertos daqui; as regras vieram de trechos do buscador. Conferir antes de usar: https://www.mercadolivre.com.br/ajuda/30228

| Ponto | O que se sabe | Fonte |
|---|---|---|
| Prazo | Compra em até 24 h após o clique | Oficial |
| Comissão | Até 16%, conforme a categoria | Oficial |
| Brinquedos e jogos | 8%, 10% ou 12%; venda indireta paga cerca de metade | Blogs, divergem |
| Pagamento | Mercado Pago, mínimo de R$ 30, em até 60 dias | Oficial |
| Proibido | Comprar pelo próprio link, grupos fechados, sites não declarados, anúncios em buscadores | Oficial |
| Usados | Não geram comissão | Oficial |
| Telegram | Páginas oficiais se contradizem. BGO e Game Box usam links de afiliado em canal público; bot privado é dúvida | Oficial e observado |
| API de afiliados | Não disponível; sem regra conhecida que libere por vendas | Oficial |

- **Link por parâmetro**: `URL-do-produto?matt_word=ETIQUETA&matt_tool=ID`, parecido com o `tag=` da Amazon. Não é documentado: a comissão pode não ser contada, sem erro visível.
- **Como testar**: gerar um link no painel, copiar os dois parâmetros para outro produto, ver se o clique conta e esperar uma venda real de outra pessoa.
- **Preço automático**: desenvolvedores relatam erro 403 na busca e nos anúncios de terceiros. O catálogo (`/products/{id}/items`) funcionou para um deles, mas um afiliado relatou perda de acesso em 23/11/2026.
- **Antes de construir**, perguntar ao suporte: o bot é canal aceito? Pode montar o link com os parâmetros?

## Concorrentes

Inscritos do Telegram em 25/12/2026. Os convites de WhatsApp não foram testados.

| Canal | Telegram | WhatsApp |
|---|---|---|
| Board Game Oferta (BGO) | https://t.me/boardoferta (2.417) | https://whatsapp.com/channel/0029VaG7BN62975JzScHYV2X |
| Compara Jogos | https://t.me/comparajogos (829) | não achado |
| Geek Informado | https://t.me/joinchat/HjBraNg7HD9kYzBh (686, só Brechó Lúdico) | https://chat.whatsapp.com/C33pWnqwoM09VJjvGFFlkn |
| Game Box | https://t.me/gameboxtabuleiro (482) | https://whatsapp.com/channel/0029Vb7bSrx1NCrV2AWZ7h3i |
| Ludofertas | https://t.me/ludofertas (446) | tem, link não achado |
| Reunião Jogos | não achado | https://chat.whatsapp.com/GarnQb5pEbi4XjAVmz4KYT |
| Leão Livros e Jogos (loja) | não achado | https://chat.whatsapp.com/BGvvfPJ4eNJHngLBoDoaQf |
| Turbofertas BG (só do buscador) | não achado | https://bit.ly/turbofertasbg |
| Promos Secretas (só do buscador) | não achado | https://chat.whatsapp.com/Cp5FlMNIu4a9e3gmZylztW |
| Ofertas do Visconde (só do buscador) | não achado | https://chat.whatsapp.com/BjkJ67pow2e1kyzzdVoYOr (pode ser de outro grupo) |

Sem link: Tabuleiro Secreto e Jogos do Ruivo. Referência geral, não só de jogos: Xet das Promoções, https://t.me/xetdaspromocoes (136 mil), que publica cupom + link em volume.

- **Compara Jogos** é o mais direto: publica o "menor preço atual" por jogo, inclusive usados, e tem bot com alertas.
- **BGO e Game Box** ensinam a resgatar o cupom no app; o BGO marca o post como "CUPOM ESGOTADO" quando acaba.
- Os canais mandam **a mesma oferta para todos**. O GameHuntr pode avisar **só quem quer aquele jogo** e dizer se o preço é bom.
- **Não competir em volume.** Se houver canal: público, 1 a 3 posts por dia, botão "Ver no GameHuntr" e aviso de link de afiliado. O bot sugere e uma pessoa aprova.

## Próximos passos sugeridos

1. Seguir BGO, Game Box, Ludofertas e Compara Jogos por uma semana; anotar posts por dia, lojas e o que faltou.
2. Testar os alertas do `@infobgbot`.
3. Escrever para a Ludopedia.
4. Cadastrar-se nos afiliados do Mercado Livre e fazer as perguntas ao suporte.
5. Só então definir o alerta (preço, usado e cupom).
