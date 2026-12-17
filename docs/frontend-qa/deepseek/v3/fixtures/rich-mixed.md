# Rich Content v2 混排样例

这是块之前的普通 Markdown 正文，包含 **强调** 与 `行内代码`。

:::otaku-ui-v2 {"specVersion":2,"root":{"type":"Stack","gap":8,"children":[{"type":"Heading","text":"推荐三部科幻电影","level":3},{"type":"MediaCollection","layout":"grid","items":[{"provider":"tmdb","provider_id":"603","media_type":"movie","title":"黑客帝国","original_title":"The Matrix","poster_url":"https://image.tmdb.org/t/p/w500/abc.jpg","year":1999,"genres":["科幻","动作"],"rating":{"value":8.7,"scale":10,"source":"TMDB"},"overview":"程序员尼奥发现现实是被机器构建的虚拟世界。","directors":["Lana Wachowski"],"cast":["Keanu Reeves","Carrie-Anne Moss"],"source_name":"TMDB","source_url":"https://www.themoviedb.org/movie/603"}]}]}}

卡片之后继续输出正文，证明流式后半段不会被块吞掉。

```ts
// 围栏内出现的前缀不能被解析
:::otaku-ui-v2 {"specVersion":2,"root":{"type":"Text","text":"不应解析"}}
```

:::otaku-ui-v2 {"specVersion":2,"root":{"type":"ComparisonTable","title":"补充对比","columns":[{"key":"a","label":"A"},{"key":"b","label":"B"}],"rows":[{"cells":["1","2"]}]}}
